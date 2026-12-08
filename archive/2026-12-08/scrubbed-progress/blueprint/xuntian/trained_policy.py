"""Frozen CPU PPO -> clocked B08 state -> WAIT/TARGET; no brokerage calls."""
from __future__ import annotations
import hashlib,json,math,subprocess
from pathlib import Path
from .market import timestamp

FEATURE_NAMES=['momentum_20','reversal_5','volatility_20','factor_score','event_score']
ACCOUNT_FIELDS=['cash_cny','nav_cny','position_quantity','sellable_quantity','drawdown','paid_fees_cny']
LAYOUT=['feature:'+x for x in FEATURE_NAMES]+['missing:'+x for x in FEATURE_NAMES]+ACCOUNT_FIELDS
TARGETS=[0,1000]

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def action_request(action):
    if type(action) is not int or action not in (0,1,2):raise ValueError('B30_DISCRETE_ACTION_REQUIRED')
    return {'kind':'WAIT'} if action==0 else {'kind':'TARGET','target_quantity':TARGETS[action-1]}

def state_problem(state,descriptor):
    if timestamp(state['cutoff'])<timestamp(descriptor['weights_available_at']):return 'weights_after_research_cutoff'
    if state.get('observation_layout')!=LAYOUT or state.get('features',{}).get('names')!=FEATURE_NAMES:
        return 'observation_schema_not_trained_16_layout'
    vector=state.get('observation_vector',[])
    if len(vector)!=16 or any(type(x) not in (int,float) or not math.isfinite(x) for x in vector):
        return 'nonfinite_or_incomplete_observation'
    if any(state['features']['missing_mask'].get(x,True) for x in FEATURE_NAMES[:-1]):
        return 'required_market_feature_missing'
    if state.get('classification')!='SYNTHETIC_MECHANISM_ONLY':return 'candidate_not_promoted_for_real_execution'
    return None


class NativeClient:
    """Bounded stdin/stdout worker; no port, daemon, task or account store."""
    def __init__(self,python,worker,dataset,stderr_path):
        self.log=Path(stderr_path).open('ab');self.requests=0
        self.process=subprocess.Popen([str(python),'-I','-B','-X','utf8',str(worker),str(dataset)],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log,text=True,encoding='utf-8',bufsize=1)
        self.worker_stats=None
    def call(self,command,**data):
        self.requests+=1
        self.process.stdin.write(json.dumps({'command':command,**data},ensure_ascii=False)+'\n');self.process.stdin.flush()
        line=self.process.stdout.readline()
        if not line:raise RuntimeError('NATIVE_WORKER_EXITED: '+str(self.process.poll()))
        value=json.loads(line)
        if not value.get('ok'):raise RuntimeError('NATIVE_WORKER: '+value.get('error','unknown'))
        return value['result']
    def close(self):
        try:
            if self.process.poll() is None:self.worker_stats=self.call('quit')
        finally:
            if self.process.stdin:self.process.stdin.close()
            try:self.process.wait(timeout=20)
            except subprocess.TimeoutExpired:self.process.terminate();self.process.wait(timeout=10)
            self.log.close()


def make_remote_gym(client,case_ids):
    import gymnasium as gym
    import numpy as np
    class NativeGym(gym.Env):
        def __init__(self):
            self.action_space=gym.spaces.Discrete(3)
            self.observation_space=gym.spaces.Box(-np.inf,np.inf,shape=(16,),dtype=np.float32)
            self.index=-1
        def reset(self,*,seed=None,options=None):
            super().reset(seed=seed);self.index=(self.index+1)%len(case_ids)
            result=client.call('reset',case_id=case_ids[self.index]);self.state=result['state']
            return np.asarray(result['observation'],dtype=np.float32),{'policy_state':self.state,'authorization':'[REDACTED]'}
        def step(self,action):
            result=client.call('step',action=int(action));self.state=result['next_state']
            return np.asarray(result['observation'],dtype=np.float32),result['reward'],result['terminated'],result['truncated'],result['info']
    return NativeGym()


class FrozenPolicy:
    def __init__(self,descriptor_path):
        import gymnasium as gym
        import numpy as np
        from stable_baselines3 import PPO
        from stable_baselines3.common.vec_env import DummyVecEnv,VecNormalize
        self.root=Path(descriptor_path).parent
        self.descriptor=json.loads(Path(descriptor_path).read_text(encoding='utf-8'))
        for name,expected in self.descriptor['files'].items():
            if sha(self.root/name)!=expected:raise ValueError('FROZEN_POLICY_BYTES_CHANGED:'+name)
        self.model=PPO.load(self.root/'policy.zip',device='cpu')
        class InferenceSpace(gym.Env):
            observation_space=gym.spaces.Box(-np.inf,np.inf,shape=(16,),dtype=np.float32)
            action_space=gym.spaces.Discrete(3)
            def reset(self,*,seed=None,options=None):super().reset(seed=seed);return np.zeros(16,dtype=np.float32),{}
        self.norm=VecNormalize.load(str(self.root/'normalization.pkl'),DummyVecEnv([InferenceSpace]))
        self.norm.training=False;self.norm.norm_reward=False
        self.count=float(self.norm.obs_rms.count)
        if self.model.observation_space.shape!=(16,) or self.model.action_space.n!=3:raise ValueError('MODEL_SPACE_MISMATCH')
    def decide(self,state):
        import numpy as np
        problem=state_problem(state,self.descriptor)
        if problem:return {'request':{'kind':'WAIT','reason':problem},'model_called':False,'missing_mask':state.get('features',{}).get('missing_mask')}
        raw=np.asarray(state['observation_vector'],dtype=np.float32)[None,:]
        observation=self.norm.normalize_obs(raw)
        action,_=self.model.predict(observation,deterministic=True)
        if float(self.norm.obs_rms.count)!=self.count:raise RuntimeError('INFERENCE_CHANGED_NORMALIZER')
        index=int(action[0]);request=action_request(index)
        return {'request':request,'model_called':True,'action_index':index,'raw_observation':raw[0].tolist(),
                'normalized_observation':observation[0].tolist(),'missing_mask':state['features']['missing_mask'],
                'weights_available_at':self.descriptor['weights_available_at'],'policy_sha256':self.descriptor['files']['policy.zip'],
                'source_refs':[x for record in state['features']['selected'] for x in record['source_refs']],
                'normalizer_count':self.count,'text_consumed':False}
    def close(self):self.norm.close()
