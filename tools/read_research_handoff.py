"""Finite, read-only excerpts from existing research and supervisor notes.

No thread status, task dispatch, polling, account, provider or model calls.
Each file is a separate observation; its text is not parsed into task truth.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

WORKSPACE = Path(__file__).resolve().parents[1]
MAX_NOTE_BYTES = 8_000_000
DEFAULT_HEAD_BYTES = 8192
CURRENT_HEAD_END = "<!-- CURRENT_HANDOFF_END -->"
DEFAULT_ROLES = ("commander", "analyst", "verifier")
ROLE_NOTES = {
    "commander": (WORKSPACE / "notes/第二任指挥官/耀世本地开发.md", "以下完整保留保存前原字节。"),
    "analyst": (WORKSPACE / "notes/预期研究分析员/耀世本地开发.md", "---"),
    "verifier": (WORKSPACE / "notes/实操验证员/耀世本地开发.md", "---"),
    "supervisor": (WORKSPACE / "private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/开发.md", CURRENT_HEAD_END),
}


def _sha(blob):
    return hashlib.sha256(blob).hexdigest()


def _signature(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def extract_prefix(text, marker, maximum_bytes):
    """Use an explicit boundary, verifying a retained-tail byte declaration."""
    if type(maximum_bytes) is not int or not 1 <= maximum_bytes <= 65536:
        raise ValueError("HEAD_BYTE_LIMIT_1_TO_65536_REQUIRED")
    if not marker or "\n" in marker or "\r" in marker:
        raise ValueError("SINGLE_LINE_BOUNDARY_REQUIRED")
    parts, size, fence = [], 0, None
    boundary_line = None
    boundary_kind, matched_marker, retained_bytes = None, None, None
    source_bytes = text.encode("utf-8")
    remaining_bytes = len(source_bytes)
    separator_bytes = 0
    limited = False
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        stripped = line.rstrip("\r\n")
        encoded = line.encode("utf-8")
        remaining_bytes -= len(encoded)
        # Four spaces/tabs are indented code, not a section delimiter.
        ordinary = not stripped.startswith("\t") and len(stripped)-len(stripped.lstrip(" ")) <= 3
        if ordinary and fence is None and stripped.strip() in (marker, CURRENT_HEAD_END):
            boundary_line = number
            boundary_kind, matched_marker = "LITERAL_LINE", stripped.strip()
            break
        if size + len(encoded) > maximum_bytes:
            prefix = encoded[:maximum_bytes-size]
            # The original text is valid Unicode; only a trailing partial
            # codepoint can be incomplete after this byte slice.
            parts.append(prefix.decode("utf-8", errors="ignore"))
            limited = True
            break
        parts.append(line)
        size += len(encoded)
        match = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", stripped)
        # The author may append this declaration to the last current sentence.
        # Keep that whole line. The retained raw tail must have exactly the
        # stated byte count; one or two intervening empty lines are separately
        # retained and counted as current-head separators, never a byte tolerance.
        if ordinary and fence is None and not match and not stripped.lstrip().startswith(">"):
            retained = re.search(r"以下([0-9]{1,8})(?:原)?字节完整保留。$", stripped)
            if retained:
                declared = int(retained[1])
                extra = remaining_bytes - declared
                separator = b""
                if 0 < extra <= 4:
                    offset = len(source_bytes) - remaining_bytes
                    candidate = source_bytes[offset:offset+extra]
                    if re.fullmatch(rb"(?:\r?\n){1,2}", candidate):
                        separator = candidate
                if extra == 0 or separator:
                    if size + len(separator) <= maximum_bytes:
                        parts.append(separator.decode("ascii"))
                        separator_bytes = len(separator)
                        boundary_line = number
                        boundary_kind = ("VERIFIED_RETAINED_UTF8_BYTES_WITH_SEPARATOR" if separator else
                                         "VERIFIED_RETAINED_UTF8_BYTES")
                        matched_marker, retained_bytes = retained[0], declared
                        break
        if match:
            run, rest = match.groups()
            if fence is None:
                fence = (run[0], len(run))
            elif run[0] == fence[0] and len(run) >= fence[1] and not rest.strip():
                fence = None
    head = "".join(parts)
    scope = ("PREFIX_THROUGH_VERIFIED_RETAINED_BYTES_MARKER" if retained_bytes is not None else
             "PREFIX_BEFORE_DECLARED_MARKER" if boundary_line is not None else
             "BYTE_LIMITED_PREFIX" if limited else "WHOLE_FILE_WITHOUT_DECLARED_MARKER")
    return dict(text=head, returnedUTF8Bytes=len(head.encode("utf-8")),
        textSHA256=_sha(head.encode("utf-8")), scope=scope,
        declaredMarker=matched_marker or marker, configuredMarker=marker,
        boundaryKind=boundary_kind, retainedUTF8Bytes=retained_bytes,
        retainedSeparatorUTF8Bytes=separator_bytes,
        markerFound=boundary_line is not None,
        markerLine=boundary_line, byteLimitReached=limited,
        historicalTailOmitted=boundary_line is not None,
        completeAtDeclaredMarker=boundary_line is not None and not limited)


def read_note_head(path, marker, maximum_bytes=DEFAULT_HEAD_BYTES):
    path = Path(path)
    before = path.stat()
    if before.st_size > MAX_NOTE_BYTES:
        raise ValueError("NOTE_EXCEEDS_BYTE_LIMIT")
    blob = path.read_bytes()
    after = path.stat()
    if _signature(before) != _signature(after) or len(blob) != after.st_size:
        raise ValueError("NOTE_CHANGED_DURING_READ_NO_EXCERPT")
    if len(blob) > MAX_NOTE_BYTES:
        raise ValueError("NOTE_EXCEEDS_BYTE_LIMIT")
    head = extract_prefix(blob.decode("utf-8-sig"), marker, maximum_bytes)
    return dict(path=str(path.resolve()), sourceBytes=len(blob), sourceSHA256=_sha(blob),
        fileModifiedAtUTC=datetime.fromtimestamp(after.st_mtime, timezone.utc).isoformat(),
        readAtUTC=datetime.now(timezone.utc).isoformat(),
        filesystemTimeMeaning="FILE_METADATA_NOT_BUSINESS_OR_MESSAGE_TIME", **head)


def build_handoff(sources, maximum_bytes=DEFAULT_HEAD_BYTES):
    observations = []
    for role, (path, marker) in sources.items():
        try:
            head = read_note_head(path, marker, maximum_bytes)
            observations.append(dict(role=role,
                readStatus="READ" if head["completeAtDeclaredMarker"] else "INCOMPLETE",
                **head))
        except (OSError, UnicodeError, ValueError) as error:
            observations.append(dict(role=role, path=str(path), readStatus="READ_FAILED",
                errorType=type(error).__name__, reason=str(error)))
    return dict(schema="RESEARCH_NOTE_HEADS_V1", observations=observations,
        observationScope="INDEPENDENT_FILE_READS_NOT_SIMULTANEOUS_THREAD_STATE",
        threadRuntimeStatus="NOT_OBSERVED", sourceNotesModified=False,
        status="READ" if all(row["readStatus"] == "READ" for row in observations) else "PARTIAL_OR_FAILED")


def save_snapshot(path, bundle):
    # A requested snapshot is new evidence, never an overwrite of an old one.
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(bundle, stream, ensure_ascii=False, indent=2)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=ROLE_NOTES, action="append")
    parser.add_argument("--max-head-bytes", type=int, default=DEFAULT_HEAD_BYTES)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.max_head_bytes <= 65536:
        parser.error("--max-head-bytes must be between 1 and 65536")
    selected = {role: ROLE_NOTES[role] for role in (args.role or DEFAULT_ROLES)}
    result = build_handoff(selected, args.max_head_bytes)
    if args.out:
        save_snapshot(args.out, result)
        summary = {k: v for k, v in result.items() if k != "observations"}
        summary["output"] = str(args.out.resolve())
        summary["observations"] = [{k: v for k, v in row.items() if k != "text"}
                                   for row in result["observations"]]
        print(json.dumps(summary, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "READ" else 2


if __name__ == "__main__":
    raise SystemExit(main())
