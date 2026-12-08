"""One bounded B30 process owning B08 episodes and the original NativeBook."""
from pathlib import Path
import json,sys,time,os
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
# Reuse the same pure-Python Gym package as B08's verified --gym-site-packages
# path. Native 3.14 NumPy/RQAlpha stay earlier on sys.path; no binary is copied.
sys.path.append('E:/Xuntian-Compute/finrl-env-20261026/Lib/site-packages')
from xuntian.policy import PolicyEpisode,make_gym_env
data=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'));started=time.process_time();requests=0
phase='preparation';resets={}
gym=None;episode=None
for line in sys.stdin:
    requests+=1
    try:
        request=json.loads(line);command=request['command']
        if command=='phase':
            if request['value'] not in ('train','reload','evaluation'):raise ValueError('UNKNOWN_PHASE')
            phase=request['value'];result={'phase':phase}
        elif command=='reset':
            if phase=='train' and request['case_id'] not in data['train_case_ids']:
                raise ValueError('HOLDOUT_FORBIDDEN_DURING_TRAINING')
            key=phase+':'+request['case_id'];resets[key]=resets.get(key,0)+1
            case=data['cases'][request['case_id']]
            episode=PolicyEpisode(paperlab_source=data['paperlab_source'],**case)
            gym=make_gym_env(episode,target_quantities=(0,1000));observation,info=gym.reset()
            result={'observation':observation.tolist(),'state':episode.state()}
        elif command=='step':
            observation,reward,terminated,truncated,info=gym.step(request['action'])
            result={'observation':observation.tolist(),'reward':reward,'terminated':terminated,
                    'truncated':truncated,'info':info,'next_state':episode.state()}
        elif command=='trajectory':result=episode.trajectory()
        elif command=='quit':result={'pid':os.getpid(),'cpu_seconds':time.process_time()-started,'requests':requests,'resets_by_phase':resets}
        else:raise ValueError('UNKNOWN_B30_COMMAND')
        print(json.dumps({'ok':True,'result':result},ensure_ascii=False,allow_nan=False),flush=True)
        if command=='quit':break
    except Exception as error:
        print(json.dumps({'ok':False,'error':type(error).__name__+': '+str(error)}),flush=True)
