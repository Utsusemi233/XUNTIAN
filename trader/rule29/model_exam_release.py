"""Owner-pinned compiler source. Market/resource paths retain their real roots."""
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import importlib.abc,importlib.util,json,sys
from observation import atomic_json


def verify(settings):
    release=settings['exam_release'];folder=Path(release['root'])
    manifest=json.loads((folder/'manifest.json').read_text('utf8'))
    identity=sha256(json.dumps(manifest['files'],sort_keys=True).encode()).hexdigest()
    if identity!=release['snapshot_sha256'] or manifest['compiler']['id']!=settings['active_id']:raise ValueError('Pinned examination release identity mismatch')
    for name,expected in manifest['files'].items():
        if sha256((folder/name).read_bytes()).hexdigest()!=expected:raise ValueError('Examination snapshot changed: '+name)
    return manifest


def lock_current(root,receipt):
    """Explicit Owner operation; never called in the minute reconciliation loop."""
    root=Path(root);receipt=Path(receipt);config=json.loads((root/'config.json').read_text('utf8'));settings=config['live_repeats']
    issued=json.loads(receipt.read_text('utf8'))['portfolios']['trader-xuntian-v1']['screenplay_plan']
    compiler=issued['compiler_version'];group=Path(settings['active_root'])
    if issued['day']!='2026-11-13' or settings['active_id']!=compiler['id']:raise ValueError('Current cohort differs from November 13 signed plan')
    source=Path(__file__).resolve().parents[1]
    for name,digest in compiler['components'].items():
        if sha256((source/name).read_bytes()).hexdigest()!=digest:raise ValueError('Recover signed source bytes before locking: '+name)
    folder=root/'exam-compiler'/compiler['id'];folder.mkdir(parents=True,exist_ok=True)
    if not (folder/'manifest.json').exists():
        # Freeze root-level policy/ledger/recognition dependencies as well as
        # the eight compiler components. B transport and market adapters stay
        # on their maintained recovery paths.
        files={}
        for path in sorted(source.glob('*.py')):
            if path.name.startswith('test_'):continue
            data=path.read_bytes();(folder/path.name).write_bytes(data);files[path.name]=sha256(data).hexdigest()
        atomic_json(folder/'manifest.json',dict(compiler=compiler,files=files,original_root=str(source),locked_at=datetime.now().astimezone().isoformat(),
            authority='Owner 2026-11-13：锁定11/13签发版；只有总监督明确“考试版升级”才能更换',
            signed_plan=dict(path=str(receipt.resolve()),sha256=sha256(receipt.read_bytes()).hexdigest(),pointer='$.portfolios.trader-xuntian-v1.screenplay_plan',day=issued['day'],id=issued['id'])))
    manifest=json.loads((folder/'manifest.json').read_text('utf8'))
    release=dict(root=str(folder.resolve()),snapshot_sha256=sha256(json.dumps(manifest['files'],sort_keys=True).encode()).hexdigest(),compiler_id=compiler['id'])
    settings['exam_release']=release;settings['upgrade_policy']='仅总监督明确写明考试版升级后人工执行；不跟随A日常源码哈希'
    settings.pop('pending',None);settings.pop('stability_seconds',None)
    verify(settings)
    for task in config['tasks']:
        if task.get('compiler_id')!=compiler['id']:continue
        task.pop('retired',None);path=Path(task['root']);info=json.loads((path/'live-config.json').read_text('utf8'))
        info['exam_release']=release;atomic_json(path/'live-config.json',info)
    protocol=json.loads((group/'protocol.json').read_text('utf8'));protocol.update(exam_release=release,upgrade_policy=settings['upgrade_policy'],scope='沿098266签发版现有账本续跑，考试编译器固定快照，日常A修订不改变本组、不触发重开')
    atomic_json(group/'protocol.json',protocol);atomic_json(root/'config.json',config)
    return release


class FrozenModule(importlib.abc.Loader):
    def __init__(self,filename,original,compiler):self.filename=filename;self.original=original;self.compiler=compiler
    def create_module(self,spec):return None
    def exec_module(self,module):
        module.__file__=str(self.original)
        exec(compile(self.filename.read_bytes(),str(self.original),'exec'),module.__dict__)
        if module.__name__=='trader.execution_compiler':module.version=lambda:deepcopy(self.compiler)


class FrozenCompiler(importlib.abc.MetaPathFinder):
    def __init__(self,folder,manifest):self.folder=folder;self.manifest=manifest
    def find_spec(self,fullname,path=None,target=None):
        if not fullname.startswith('trader.') or fullname.count('.')!=1:return None
        name=fullname.split('.')[-1]+'.py'
        if name not in self.manifest['files']:return None
        loader=FrozenModule(self.folder/name,Path(self.manifest['original_root'])/name,self.manifest['compiler'])
        return importlib.util.spec_from_loader(fullname,loader,origin=str(self.folder/name))


def install(root):
    info=json.loads((Path(root)/'live-config.json').read_text('utf8'))
    if not info.get('exam_release'):return None
    settings=dict(active_id=info['compiler_version']['id'],exam_release=info['exam_release']);manifest=verify(settings)
    names={'trader.'+Path(name).stem for name in manifest['files'] if name!='__init__.py'}
    if names.intersection(sys.modules):raise RuntimeError('Install frozen compiler before importing trader policy modules')
    sys.meta_path.insert(0,FrozenCompiler(Path(info['exam_release']['root']),manifest))
    return info['exam_release']
