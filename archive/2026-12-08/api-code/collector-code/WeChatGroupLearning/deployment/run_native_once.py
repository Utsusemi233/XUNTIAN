"""Explicit native cutover gate; no automatic key extraction or account discovery."""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import json
import runpy
import sys
from native_preflight import ROOT, probe


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--scheduled', action='store_true')
    args = p.parse_args()
    receipt = {'started_utc': datetime.now(timezone.utc).isoformat(), 'collector_started': False,
               'process_key_extraction_allowed': False, 'schedule_registered': False}
    gate_file = ROOT / 'deployment/native-cutover.json'
    try:
        if not gate_file.exists():
            receipt['status'] = 'BLOCKED_NATIVE_CUTOVER_NOT_CONFIRMED'
            receipt['required'] = ['Owner confirmed account and E-drive data directory in native client',
                                   'root confirmed source schedule stopped', 'matching saved-key verification',
                                   'target live vault and explicit replica_config prepared without overwriting an existing vault']
        else:
            gate = json.loads(gate_file.read_text(encoding='utf-8'))
            assert gate.get('owner_confirmed_native_account') is True
            assert gate.get('source_schedule_stopped_confirmed') is True
            db_storage = Path(gate['db_storage']).resolve()
            assert db_storage.is_relative_to(Path(r'E:\XUNTIAN').resolve())
            config = json.loads((ROOT / 'data/private/replica_config.json').read_text(encoding='utf-8'))
            assert Path(config['db_storage']).resolve() == db_storage
            live_vault = ROOT / 'data/private/replica_keys.dpapi'
            result = probe(db_storage, live_vault)
            assert result['all_required_saved_keys_valid'] is True
            # probe has disabled upstream extraction and process enumeration in this process.
            receipt['saved_key_preflight'] = result
            receipt['collector_started'] = True
            sys.path.insert(0, str(ROOT))
            script = ROOT / ('scheduled_entry.py' if args.scheduled else 'collector.py')
            sys.argv = [str(script)]
            runpy.run_path(str(script), run_name='__main__')
            receipt['status'] = 'FINITE_COLLECTOR_RETURNED_REQUIRES_OUTPUT_VERIFICATION'
    except SystemExit as exc:
        receipt['collector_exit_code'] = exc.code
        receipt['status'] = 'COLLECTOR_EXITED_REQUIRES_OUTPUT_VERIFICATION'
    except Exception as exc:
        receipt['status'] = 'FAILED_NO_AUTOMATIC_KEY_EXTRACTION'
        receipt['error_type'] = type(exc).__name__
    target = ROOT / 'deployment' / ('native-gate-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    target.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, ensure_ascii=False))
    return 0 if receipt.get('status') == 'FINITE_COLLECTOR_RETURNED_REQUIRES_OUTPUT_VERIFICATION' else 2


if __name__ == '__main__':
    raise SystemExit(main())
