"""B30: one pre-frozen CPU PPO candidate; no old experiment/account writes."""
from pathlib import Path
from datetime import datetime,timezone
import argparse,hashlib,importlib.metadata,json,os,sys,time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xuntian.trained_policy import NativeClient,make_remote_gym,FrozenPolicy,sha,action_request,LAYOUT,FEATURE_NAMES

def now():return datetime.now(timezone.utc).isoformat()
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def fingerprint(model):
    h=hashlib.sha256()
    for key,tensor in sorted(model.policy.state_dict().items()):
        h.update(key.encode());h.update(tensor.detach().cpu().numpy().tobytes())
    return h.hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True);args=parser.parse_args()
    root=args.root;run=root/'run-01';run.mkdir(exist_ok=False)
    cases=root/'cases.json';data=json.loads(cases.read_text(encoding='utf-8'))
    import numpy as np,torch
    from stable_baselines3 import PPO
    from stable_baselines3.common.vec_env import DummyVecEnv,VecNormalize
    torch.set_num_threads(2);seed=20261135
    started=time.perf_counter();cpu_started=time.process_time()
    state={'status':'preparing','pid':os.getpid(),'started_at':now(),'optimizer_training_runs':0,'external_model_calls':0,'promoted':False}
    save(run/'state.json',state)
    client=NativeClient('E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/python.exe',
        Path(__file__).with_name('trained_policy_native_worker.py'),cases,run/'native-worker.stderr.log')
    try:
        probe=client.call('reset',case_id='T0');assert len(probe['observation'])==16
        dry=client.call('step',action=2)
        save(run/'pretraining_native_probe.json',{'initial':probe,'transition':dry})
        env=make_remote_gym(client,data['train_case_ids'])
        norm=VecNormalize(DummyVecEnv([lambda:env]),norm_obs=True,norm_reward=False,clip_obs=10.)
        parameters={'learning_rate':.0003,'n_steps':64,'batch_size':32,'n_epochs':4,'gamma':.99,'gae_lambda':.95,
                    'ent_coef':0.,'vf_coef':.5,'max_grad_norm':.5,'clip_range':.2}
        model=PPO('MlpPolicy',norm,seed=seed,device='cpu',verbose=0,policy_kwargs={'net_arch':[32,32]},**parameters)
        before=fingerprint(model);model.save(run/'initial-policy.zip')
        code=[Path(__file__),Path(__file__).with_name('trained_policy_native_worker.py'),
              Path(__file__).parents[1]/'xuntian/trained_policy.py',Path(__file__).parents[1]/'xuntian/policy.py',
              Path(__file__).parents[1]/'xuntian/simulation.py',root/'prepare_cases.py']
        protocol={'id':'B30-CPU-PPO-one-candidate-v1','frozen_at':now(),'classification':'SYNTHETIC_MECHANISM_ONLY',
            'device':'cpu','torch_threads':2,'seed':seed,'total_timesteps':1024,'parameters':parameters,'net_arch':[32,32],
            'cases_sha256':sha(cases),'train_case_ids':data['train_case_ids'],'holdout_case_ids':data['holdout_case_ids'],
            'feature_layout':LAYOUT,'feature_path':'run_research -> research_features -> PolicyEpisode -> FrozenPolicy',
            'normalization':'VecNormalize fitted on train cases only; frozen for reload/evaluation, rewards unnormalized',
            'actions':{'0':'WAIT','1':'TARGET0','2':'TARGET1000'},'reward':'existing native NAV delta net of already-paid fees * .0001',
            'initial_policy_sha256':sha(run/'initial-policy.zip'),'initial_tensor_fingerprint':before,
            'code_sha256':{str(p):sha(p) for p in code},'evaluation_budget':'one decision per frame, at most eight per case per arm',
            'arms':['trained_ppo','untrained_wait','simple_factor_rule'],
            'simple_rule':'TARGET1000 if visible factor_score > 0 else TARGET0; WAIT at target/missing required feature',
            'selection':'one fixed seed/hyperparameter set; no score-driven retries or policy promotion',
            'limits':['synthetic future clock, no actual future market data','unknown event_score masked, text not consumed',
                      'B25 adjusted prices not used as cash execution prices','no prospective profit or policy upgrade claim']}
        save(run/'protocol.json',protocol);protocol_sha=sha(run/'protocol.json')
        client.call('phase',value='train');state.update(status='training',protocol_sha256=protocol_sha,optimizer_training_runs=1,
            initial_tensor_fingerprint=before);save(run/'state.json',state)
        tick=time.perf_counter();model.learn(total_timesteps=1024);training_seconds=time.perf_counter()-tick
        after=fingerprint(model)
        if model.num_timesteps!=1024 or before==after:raise RuntimeError('CANDIDATE_DID_NOT_TRAIN_AS_FROZEN')
        norm.training=False;norm.norm_reward=False
        model.save(run/'policy.zip');norm.save(str(run/'normalization.pkl'));weights_at=now()
        descriptor={'id':'B30-frozen-synthetic-ppo-v1','protocol_sha256':protocol_sha,'weights_available_at':weights_at,
            'feature_names':FEATURE_NAMES,'observation_layout':LAYOUT,'classification':'SYNTHETIC_MECHANISM_ONLY',
            'files':{name:sha(run/name) for name in ('policy.zip','normalization.pkl')},'promotion':False}
        save(run/'descriptor.json',descriptor)
        state.update(status='trained',actual_timesteps=int(model.num_timesteps),training_seconds=training_seconds,
            trained_tensor_fingerprint=after,trainable_parameters=sum(p.numel() for p in model.policy.parameters()),
            normalization_count=float(norm.obs_rms.count),weights_available_at=weights_at)
        save(run/'state.json',state)
        client.call('phase',value='reload');probe=client.call('reset',case_id='T0')
        raw=np.asarray(probe['observation'],dtype=np.float32)[None,:]
        expected,_=model.predict(norm.normalize_obs(raw),deterministic=True)
        loaded=FrozenPolicy(run/'descriptor.json');actual=loaded.decide(probe['state'])
        if int(expected[0])!=actual.get('action_index'):raise RuntimeError('RELOADED_ACTION_DIFFERS')
        save(run/'reload.json',{'deterministic_action_identical':True,'expected':int(expected[0]),'actual':actual,
                              'normalization_count':loaded.count,'training_tensor_fingerprint':after,
                              'reloaded_tensor_fingerprint':fingerprint(loaded.model)})
        if after!=fingerprint(loaded.model):raise RuntimeError('RELOADED_PARAMETERS_DIFFER')
        client.call('phase',value='evaluation');evaluations=[]
        for case_id in data['holdout_case_ids']:
            for arm in protocol['arms']:
                current=client.call('reset',case_id=case_id);actions=[]
                for i in range(8):
                    ps=current['state'] if 'state' in current else current['next_state']
                    if ps is None:break
                    if arm=='trained_ppo':decision=loaded.decide(ps);request=decision['request']
                    elif arm=='untrained_wait':decision={'request':{'kind':'WAIT'},'model_called':False};request=decision['request']
                    else:
                        score=ps['features']['values']['factor_score'];quantity=1000 if score is not None and score>0 else 0
                        request={'kind':'WAIT'} if quantity==ps['account']['position_quantity'] or score is None else {'kind':'TARGET','target_quantity':quantity}
                        decision={'request':request,'model_called':False}
                    index=0 if request['kind']=='WAIT' else 1 if request['target_quantity']==0 else 2
                    current=client.call('step',action=index)
                    actions.append({'state':ps,'decision':decision,'transition':current['info']['transition']})
                    if current['terminated'] or current['truncated']:break
                trajectory=client.call('trajectory')
                evaluations.append({'case_id':case_id,'arm':arm,'actions':actions,'trajectory':trajectory})
                save(run/'evaluations.json',evaluations)
                print(json.dumps({'stage':'evaluation','case':case_id,'arm':arm,'steps':len(actions),
                    'complete':trajectory['complete_horizon'],'reward_available':trajectory['reward_available']},ensure_ascii=False),flush=True)
        # Read original B25 cutoff, never overwrite it with the newly trained policy.
        b25=Path(root.parent/'real-three-way/frozen-02/forward-inputs.json')
        source=json.loads(b25.read_text(encoding='utf-8'));old_cutoff=source['snapshot']['cutoff']
        old_receipt=loaded.decide({'cutoff':old_cutoff})
        save(run/'b25_readonly_gate.json',{'source_path':str(b25),'source_sha256':sha(b25),'frozen_research_cutoff':old_cutoff,
             'new_weights_available_at':weights_at,'decision':old_receipt,'input_not_rewritten':True,
             'adjusted_research_prices_not_execution_quotes':True})
        loaded.close();norm.close();client.close()
        if sha(run/'protocol.json')!=protocol_sha:raise RuntimeError('FROZEN_PROTOCOL_CHANGED')
        if sha(cases)!=protocol['cases_sha256']:raise RuntimeError('FROZEN_DATA_CHANGED')
        for name,expected in protocol['code_sha256'].items():
            if sha(name)!=expected:raise RuntimeError('FROZEN_CODE_CHANGED:'+name)
        state.update(status='complete',completed_at=now(),wall_seconds=time.perf_counter()-started,
            learner_cpu_seconds=time.process_time()-cpu_started,native_worker=client.worker_stats,
            interpreter_versions={k:importlib.metadata.version(k) for k in ('stable-baselines3','torch','gymnasium','numpy')},
            api_calls=0,api_cost_cny=0,local_electricity_or_money_cost=None,policy_promotion=False)
        save(run/'state.json',state);print(json.dumps({k:state[k] for k in ('status','actual_timesteps','training_seconds','wall_seconds','learner_cpu_seconds','native_worker')},ensure_ascii=False))
    except Exception as error:
        state.update(status='failed',failed_at=now(),error=type(error).__name__+': '+str(error));save(run/'state.json',state)
        raise
    finally:
        if client.process.poll() is None:client.close()

if __name__=='__main__':main()
