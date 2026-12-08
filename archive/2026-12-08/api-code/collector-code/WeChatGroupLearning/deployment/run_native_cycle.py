"""One bounded native collection, verification and clean publication cycle."""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import json
import msvcrt
import os
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
PYTHON = str(Path(sys.executable).with_name('python.exe')) if Path(sys.executable).name.lower() == 'pythonw.exe' else sys.executable
MIN_PUBLISH_RESERVE_SECONDS = 180


def state():
    with sqlite3.connect((ROOT/'data/messages.sqlite').as_uri()+'?mode=ro',uri=True) as c:
        c.execute('PRAGMA query_only=ON')
        return {'versions':c.execute('SELECT count(*) FROM messages').fetchone()[0],
                'logical_current':c.execute('SELECT count(*) FROM latest_messages').fetchone()[0],
                'watermarks':{'|'.join((g,s)):i for g,s,i in c.execute(
                    'SELECT group_id,shard,max(local_id) FROM source_current_messages GROUP BY group_id,shard')}}


def record_publication(result, publication, collection_path):
    assert publication.get('pointer_published') is True and publication.get('duplicate_logical_server_ids')==0
    assert Path(publication['collection_receipt']).resolve()==collection_path.resolve()
    result.update(snapshot=publication['snapshot'],snapshot_root=publication['snapshot_root'],
                  counts=publication['counts'],new_native_message_cli_proof=publication.get('new_native_message_cli_proof'),
                  actual_queries=publication['actual_queries'],storage_maintenance=publication['storage_maintenance'],
                  publication_status=publication['status'],publication_job=publication.get('job_directory'))


def publication_outcome(publication, exit_code):
    status=publication['status'];maintenance=publication['storage_maintenance']['status']
    if status=='NATIVE_COLLECTION_CLEAN_PUBLISHED' and maintenance in ('COMPLETED','NOT_REQUIRED') and exit_code==0:
        return 'NATIVE_CYCLE_COLLECTED_VERIFIED_PUBLISHED',0
    if status=='SNAPSHOT_PUBLISHED_MAINTENANCE_FAILED' and maintenance=='FAILED' and exit_code!=0:
        return 'NATIVE_CYCLE_PUBLISHED_MAINTENANCE_FAILED',1
    if status=='SNAPSHOT_PUBLISHED_MAINTENANCE_INCOMPLETE' and maintenance=='INCOMPLETE_BOUNDED' and exit_code!=0:
        return 'NATIVE_CYCLE_PUBLISHED_MAINTENANCE_INCOMPLETE',1
    raise ValueError('Publisher exit and maintenance status are inconsistent')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scheduled',action='store_true')
    args=parser.parse_args()
    started=datetime.now(timezone.utc)
    cycle=ROOT/'deployment/cycles'/started.strftime('%Y%m%dT%H%M%S%fZ')
    cycle.mkdir(parents=True,exist_ok=False)
    result={'started_utc':started.isoformat(),'cycle_directory':str(cycle),'scheduled':args.scheduled,
            'maximum_seconds':540,'process_key_extraction_allowed':False,'learning_cursor_changed':False,
            'qq_modified':False,'status':'STARTING'}
    timings = result['stage_seconds'] = {}
    (cycle/'started.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    lock=(ROOT/'deployment/native_cycle.lock').open('a+b')
    if lock.tell()==0:
        lock.write(b'0');lock.flush()
    lock.seek(0)
    acquired=False
    deadline=time.monotonic()+540
    try:
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            acquired=True
        except OSError:
            result['status']='SKIPPED_EXISTING_NATIVE_CYCLE'
            return 0
        stage='archive_before_collection'
        stage_started=time.monotonic()
        before=state();result['before']=before
        timings[stage]=round(time.monotonic()-stage_started,2)
        env=dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONDONTWRITEBYTECODE='1')
        command=[PYTHON,'-B',str(ROOT/'deployment/run_native_once.py')]
        if args.scheduled:
            command.append('--scheduled')
        stage='collection'
        stage_started=time.monotonic()
        with (cycle/'collector.stdout.private.log').open('xb') as out,(cycle/'collector.stderr.private.log').open('xb') as err:
            collect=subprocess.run(command,cwd=ROOT,stdout=out,stderr=err,env=env,
                       timeout=min(420,max(1,deadline-time.monotonic())),
                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        timings[stage]=round(time.monotonic()-stage_started,2)
        stage='archive_after_collection'
        stage_started=time.monotonic()
        result['collector_exit_code']=collect.returncode
        assert collect.returncode==0,'Collector did not return a verified success'
        receipt=json.loads((ROOT/'latest.json').read_text(encoding='utf-8'))
        assert datetime.fromisoformat(receipt['started_at']).astimezone(timezone.utc)>=started
        assert receipt.get('finished_at') and len(receipt['groups'])==5
        path=Path(receipt['receipt_path'])
        assert path.is_file() and path.resolve().is_relative_to(ROOT/'runs')
        after=state();result['after']=after
        new_versions=sum(g['new_versions'] for g in receipt['groups'])
        new_logical=sum(g['identity_counts']['new_logical_messages'] for g in receipt['groups'])
        assert after['versions']-before['versions']==new_versions
        assert after['logical_current']-before['logical_current']==new_logical
        assert all(after['watermarks'].get(k,-1)>=v for k,v in before['watermarks'].items())
        advanced=[k for k,v in after['watermarks'].items() if v>before['watermarks'].get(k,-1)]
        result.update(collection_receipt=str(path),new_versions=new_versions,new_logical_messages=new_logical,
                      watermarks_advanced=advanced,group_identity_counts={g['key']:g['identity_counts'] for g in receipt['groups']},
                      source_rows_rechecked={g['key']:g['source_rows_rechecked'] for g in receipt['groups']},
                      warnings_present=bool(receipt.get('warnings')))
        timings[stage]=round(time.monotonic()-stage_started,2)
        stage='media'
        stage_started=time.monotonic()
        # Publish verified messages first when there is no time for both.
        if deadline-time.monotonic() < MIN_PUBLISH_RESERVE_SECONDS:
            result['media_capture']={'status':'DEFERRED_TO_PRESERVE_PUBLICATION_TIME'}
        else:
            try:
                sys.path.insert(0,str(ROOT))
                from media_capture import saved_reader,capture
                reader=saved_reader()
                groups=json.loads((ROOT/'groups.json').read_text(encoding='utf-8'))['groups']
                counts={}
                for group in groups:
                    if deadline-time.monotonic() < MIN_PUBLISH_RESERVE_SECONDS:
                        status='PARTIAL_DEFERRED_TO_PRESERVE_PUBLICATION_TIME'
                        break
                    for entry in capture(group['key'],2,reader):
                        counts[entry['status']]=counts.get(entry['status'],0)+1
                else:
                    status='FINITE_LOCAL_MEDIA_CHECK_FINISHED'
                result['media_capture']={'status':status,'sample_per_group':2,
                                         'counts':counts,'manifest':str(ROOT/'exports/media/manifest.json'),
                                         'process_key_extraction_allowed':False,'ui_actions':False,
                                         'network_downloads':False,'actual_visual_read':False}
            except Exception as exc:
                result['media_capture']={'status':'FAILED_MESSAGES_RETAINED','error_type':type(exc).__name__,
                                         'process_key_extraction_allowed':False,'actual_visual_read':False}
        timings[stage]=round(time.monotonic()-stage_started,2)
        stage='publication'
        stage_started=time.monotonic()
        publisher_timeout=max(1,min(300,deadline-time.monotonic()))
        checkpoint=cycle/'publication.json'
        command=[PYTHON,'-B',str(ROOT/'deployment/publish_native_snapshot.py'),
                 '--collection-receipt',str(path),'--run-id','native-'+started.strftime('%Y%m%dT%H%M%SZ'),
                 '--checkpoint',str(checkpoint),'--timeout-seconds',str(publisher_timeout)]
        with (cycle/'publish.stdout.private.log').open('xb') as out,(cycle/'publish.stderr.private.log').open('xb') as err:
            publish=subprocess.run(command,cwd=ROOT,stdout=out,stderr=err,env=env,
                         timeout=publisher_timeout,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        timings[stage]=round(time.monotonic()-stage_started,2)
        publication=json.loads((cycle/'publish.stdout.private.log').read_text(encoding='utf-8'))
        record_publication(result,publication,path)
        result['publisher_exit_code']=publish.returncode
        result['status'],exit_code=publication_outcome(publication,publish.returncode)
        return exit_code
    except Exception as exc:
        result.update(status='NATIVE_CYCLE_FAILED_NO_AUTOMATIC_RETRY',error_type=type(exc).__name__,error=str(exc))
        if 'stage' in locals():
            result['failed_stage']=stage
            timings[stage]=round(time.monotonic()-stage_started,2)
        checkpoint_path=cycle/'publication.json'
        if checkpoint_path.is_file() and result.get('collection_receipt'):
            try:
                publication=json.loads(checkpoint_path.read_text(encoding='utf-8'))
                record_publication(result,publication,Path(result['collection_receipt']))
                result['status']='NATIVE_CYCLE_PUBLISHED_FOLLOWUP_FAILED'
            except (OSError,ValueError,KeyError,AssertionError):
                result['publication_checkpoint_unreadable_or_invalid']=True
        return 1
    finally:
        result['ended_utc']=datetime.now(timezone.utc).isoformat()
        path=cycle/'receipt.json'
        path.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if acquired:
            temp=ROOT/'deployment/.last-native-cycle.tmp'
            temp.write_text(json.dumps({'cycle_receipt':str(path),'status':result['status'],
                            'snapshot':result.get('snapshot'),'ended_utc':result['ended_utc']},ensure_ascii=False)+'\n',encoding='utf-8')
            os.replace(temp,ROOT/'deployment/last-native-cycle.json')
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
        lock.close()
        if sys.stdout is not None:
            print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    raise SystemExit(main())
