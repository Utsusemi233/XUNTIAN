"""Read saved Jin10 quote clocks or explicit failed calls without networking.

A business return, a source clock and an execution certificate are separate.
This command reports recorded clocks and ages, using receipt completion times.
"""
import argparse
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re

MAX_BYTES = 8 * 1024 * 1024
CODE = re.compile(r'[A-Za-z0-9_.-]{1,32}\Z')
FULL_TIME = re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}')
BUSINESS = {'SUCCESS', 'ERROR', 'NOT_EVALUATED', 'UNSUPPORTED_SCHEMA', 'CATALOG_ONLY'}


def _instant(value):
    if not isinstance(value, str) or len(value) > 128 or not FULL_TIME.match(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _code(value):
    return value if isinstance(value, str) and CODE.fullmatch(value) else None


def _price(value):
    if type(value) not in (str, int, float) or len(str(value)) > 80:
        return None
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return None
    return str(parsed) if parsed.is_finite() and parsed > 0 else None


def _payload(entry):
    """Follow the existing classifier's representation choice, not a new vote."""
    if entry.get('error'):
        return None, 'RECORDED_CALL_ERROR'
    result = entry.get('result')
    if not isinstance(result, dict):
        return None, 'MISSING_RESULT'
    if 'http' in result:
        status = result['http']
        if type(status) is not int or not 200 <= status < 300:
            return None, 'HTTP_NOT_SUCCESS'
        body, representation = result.get('payload'), 'http.payload'
    else:
        if result.get('isError') or result.get('error'):
            return None, 'MCP_ERROR'
        if result.get('structuredContent') is not None:
            body, representation = result['structuredContent'], 'structuredContent'
        else:
            blocks = result.get('content')
            if not isinstance(blocks, list):
                return None, 'MISSING_PAYLOAD'
            text = '\n'.join(block['text'] for block in blocks if isinstance(block, dict)
                             and block.get('type') == 'text' and isinstance(block.get('text'), str))
            try:
                body = json.loads(text)
            except (TypeError, ValueError):
                return None, 'UNPARSED_TEXT_PAYLOAD'
            representation = 'joinedTextJSON'
    if not isinstance(body, dict) or body.get('error') or type(body.get('status')) is not int or body['status'] != 200:
        return None, 'JIN10_PAYLOAD_NOT_SUCCESS'
    data = body.get('data')
    return (data, representation) if isinstance(data, dict) else (None, 'MISSING_QUOTE_DATA')


def _quote_row(entry, index, session_completed, session_expected=True):
    row = {'requestIndex': index, 'diagnostics': []}
    if entry.get('provider') != 'jin10':
        row['diagnostics'].append('UNSUPPORTED_PROVIDER')
        return row
    assessment = entry.get('assessment')
    business = assessment.get('business') if isinstance(assessment, dict) else None
    row['recordedBusiness'] = business if isinstance(business, str) and business in BUSINESS else 'UNAVAILABLE'
    arguments = entry.get('arguments')
    request_code = _code(arguments.get('code')) if isinstance(arguments, dict) else None
    row['requestedCode'] = request_code
    data, representation = _payload(entry)
    row['representation'] = representation
    if data is None:
        row['diagnostics'].append(representation)
        return row
    native_code = _code(data.get('code'))
    row['nativeCode'] = native_code
    if request_code is None or native_code != request_code:
        row['diagnostics'].append('QUOTE_CODE_MISSING_OR_MISMATCHED')
    row['displayedValue'] = _price(data.get('close'))
    if row['displayedValue'] is None:
        row['diagnostics'].append('QUOTE_VALUE_NOT_POSITIVE_FINITE')
    source = _instant(data.get('time'))
    completed = _instant(entry.get('completedAt'))
    row['sourceTimeISO'] = source.isoformat() if source else None
    row['requestCompletedAtISO'] = completed.isoformat() if completed else None
    row['ageAtRequestCompletionSeconds'] = (completed-source).total_seconds() if source and completed else None
    row['ageAtSessionCompletionSeconds'] = (session_completed-source).total_seconds() if source and session_completed else None
    if source is None:
        row['diagnostics'].append('SOURCE_FULL_DATE_SECONDS_AND_OFFSET_UNAVAILABLE')
    if completed is None:
        row['diagnostics'].append('REQUEST_COMPLETION_TIME_UNAVAILABLE')
    if session_expected and session_completed is None:
        row['diagnostics'].append('SESSION_COMPLETION_TIME_UNAVAILABLE')
    if any(row[key] is not None and row[key] < 0 for key in
           ('ageAtRequestCompletionSeconds', 'ageAtSessionCompletionSeconds')):
        row['diagnostics'].append('SOURCE_CLOCK_AFTER_RECORDED_COMPLETION')
    return row


def inspect_quote_receipt(path, limit=20):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('LIMIT_MUST_BE_1_TO_1000')
    path = Path(path).resolve(strict=True)
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('RECEIPT_EXCEEDS_8_MIB')
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError('RECEIPT_EXCEEDS_8_MIB')
    obj = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(obj, dict):
        raise ValueError('SUPPORTED_QUOTE_RECEIPT_REQUIRED')
    if 'results' in obj:
        if not isinstance(obj['results'], list):
            # A damaged session is not a direct-call fallback.
            raise ValueError('SHARED_SESSION_TOP_LEVEL_RESULTS_REQUIRED')
        kind, entries = 'SHARED_SESSION', obj['results']
        completed = _instant(obj.get('completedAt'))
    elif obj.get('provider') == 'jin10' and obj.get('tool') == 'get_quote':
        kind, entries, completed = 'DIRECT_CALL', [obj], None
    else:
        raise ValueError('SUPPORTED_QUOTE_RECEIPT_REQUIRED')
    is_session = kind == 'SHARED_SESSION'
    # Attempts may mirror results. Only the declared top-level layout is read.
    rows, skipped = [], 0
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            rows.append({'requestIndex': index, 'diagnostics': ['MALFORMED_RESULT_ENTRY']})
        elif entry.get('tool') == 'get_quote':
            rows.append(_quote_row(entry, index, completed, session_expected=is_session))
        else:
            skipped += 1
    clocks = [_instant(row.get('sourceTimeISO')) for row in rows]
    clocks = [at for at in clocks if at is not None]
    return {'schema': 'SAVED_QUOTE_CLOCK_OBSERVATION_V1',
            'receiptKind': kind, 'sessionAgeApplicable': is_session,
            'source': {'path': str(path), 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()},
            'observationOnly': True, 'scoringOrExecutionEligibilityDetermined': False,
            'ageBasis': 'recorded receipt completion, never current wall clock',
            'sessionCompletedAtISO': completed.isoformat() if completed else None,
            'clientClosedDeclared': obj.get('clientClosed') if type(obj.get('clientClosed')) is bool else None,
            'inputResultEntries': len(entries), 'skippedNonQuoteCalls': skipped,
            'quoteOrMalformedRows': len(rows), 'parsedSourceClocks': len(clocks),
            'sourceTimeSpreadSeconds': (max(clocks)-min(clocks)).total_seconds() if len(clocks) >= 2 else None,
            'spreadScope': ('all parsed quote source clocks in top-level results' if is_session else
                            'single saved direct quote call; no cross-quote comparison'),
            'limit': limit, 'truncated': len(rows) > limit, 'quotes': rows[:limit]}


def inspect_call_failure(path):
    """Observe a recorded SDK rejection without reclassifying the old receipt."""
    path = Path(path).resolve(strict=True)
    before = path.stat()
    if before.st_size > MAX_BYTES:
        raise ValueError('RECEIPT_EXCEEDS_8_MIB')
    with path.open('rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    after = path.stat()
    signature = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    if len(raw) > MAX_BYTES or signature(before) != signature(after):
        raise ValueError('RECEIPT_CHANGED_OR_TOO_LARGE')
    obj = json.loads(raw.decode('utf-8-sig'))
    if (not isinstance(obj, dict) or obj.get('command') != 'call' or
            not isinstance(obj.get('error'), str) or not obj['error'].strip()):
        raise ValueError('EXPLICIT_SAVED_FAILED_CALL_REQUIRED')
    phase = obj.get('accessPhase')
    phase = phase if isinstance(phase, dict) else {}
    prefix = "McpError: MCP error -32602: Structured content does not match the tool's output schema: "
    error = obj['error']
    qualified = (phase.get('operation') == 'callTool' and phase.get('state') == 'ENTERED'
                 and 'result' not in obj and len(error) <= 2048
                 and error.startswith(prefix) and len(error) > len(prefix))
    field = re.fullmatch(r'((?:data/){1,3}[A-Za-z_][A-Za-z0-9_/]{0,120}) must be '
                         r'(string|object|array|number|integer|boolean|null)', error[len(prefix):]) if qualified else None
    assessment = obj.get('assessment')
    assessment = assessment if isinstance(assessment, dict) else {}
    allowed = {'transport': {'FAILED', 'COMPLETED', 'HTTP_ERROR'},
               'protocol': {'NOT_APPLICABLE', 'SDK_COMPLETED', 'SDK_COMPLETED_HTTP_STATUS_NOT_EXPOSED'},
               'business': BUSINESS}
    recorded = {key: assessment.get(key) if assessment.get(key) in values else 'UNAVAILABLE'
                for key, values in allowed.items() if isinstance(assessment.get(key), str)}
    provider = obj.get('provider')
    providers = {'eastmoney', 'jin10', 'iwencai', 'fuyao-a-share', 'fuyao-a-share-index',
                 'fuyao-financial', 'fuyao-futures', 'fuyao-hk-stock', 'fuyao-us-stock'}
    tool = obj.get('tool')
    safe_tool = tool if isinstance(tool, str) and re.fullmatch(r'(?:get_|list_|search_|mx_|read_)[A-Za-z0-9_]{1,80}', tool) else None
    completed = _instant(obj.get('completedAt'))
    return {'schema': 'SAVED_CALL_FAILURE_OBSERVATION_V1',
            'source': {'path': str(path), 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(),
                       'beforeAfterStatStable': True},
            'provider': provider if isinstance(provider, str) and provider in providers else None,
            'tool': safe_tool, 'recordedAssessment': recorded,
            'diagnostic': 'SDK_OUTPUT_SCHEMA_REJECTION_RECORDED' if qualified else 'FAILED_CALL_LAYER_NOT_LOCALIZED',
            'failedSchemaPath': field[1] if field else None, 'expectedSchemaType': field[2] if field else None,
            'resultFieldPresent': 'result' in obj,
            'savedCompletedAtISO': completed.isoformat() if completed else None,
            'evidenceBasis': 'SAVED_CLIENT_RECORD_NOT_NETWORK_CAPTURE',
            'upstreamTransportDetermined': False, 'upstreamBusinessDetermined': False,
            'actualRejectedValueKnown': False, 'observationOnly': True,
            'scoringOrExecutionEligibilityDetermined': False,
            'sourceReceiptModified': False, 'rawErrorTextCopied': False,
            'requestArgumentsCopied': False, 'sdkValidationBypassed': False, 'automaticRetry': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt', type=Path)
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--call-failure', action='store_true', help='Observe one saved failed MCP call; no quote scoring or retry')
    args = parser.parse_args()
    if args.call_failure and args.limit != 20:
        parser.error('--limit is quote-only; failure mode reads one saved call')
    try:
        result = inspect_call_failure(args.receipt) if args.call_failure else inspect_quote_receipt(args.receipt, args.limit)
    except (OSError, ValueError, UnicodeError):
        print(json.dumps({'error': 'RECEIPT_NOT_READABLE_OR_UNSUPPORTED'}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
