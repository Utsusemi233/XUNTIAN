"""Read the replay's large immutable NumPy bundle without duplicating RAM."""
from pathlib import Path
import json,pickle,struct
import numpy as np


class DiskBuffers(pickle._Unpickler):
    def __init__(self,stream,folder):
        super().__init__(stream);self.folder=Path(folder);self.serial=0
    def load_bytearray8(self):
        length=struct.unpack('<Q',self.read(8))[0]
        if length==0:self.append(bytearray());return
        self.serial+=1;path=self.folder/f'buffer-{self.serial}.bin'
        with path.open('wb') as target:
            left=length
            while left:
                block=self.read(min(left,4*1024*1024))
                if not block:raise EOFError('Incomplete replay buffer')
                target.write(block);left-=len(block)
        self.append(np.memmap(path,dtype='u1',mode='r',shape=(length,)))
    dispatch=pickle._Unpickler.dispatch.copy()
    dispatch[pickle.BYTEARRAY8[0]]=load_bytearray8


class ArrayReferences(pickle.Pickler):
    def persistent_id(self,obj):
        if not isinstance(obj,np.ndarray) or obj.dtype.hasobject:return None
        base=obj
        while base is not None and not isinstance(base,np.memmap):base=getattr(base,'base',None)
        if base is None:return None
        return ('replay-array',Path(base.filename).name,obj.dtype,obj.shape,
                'F' if obj.flags.f_contiguous and not obj.flags.c_contiguous else 'C',obj.ctypes.data-base.ctypes.data)


class MappedReferences(pickle.Unpickler):
    def __init__(self,stream,folder):super().__init__(stream);self.folder=Path(folder);self.arrays={}
    def persistent_load(self,ref):
        kind,name,dtype,shape,order,offset=ref
        if kind!='replay-array':raise pickle.UnpicklingError(kind)
        if ref not in self.arrays:self.arrays[ref]=np.memmap(self.folder/name,dtype=dtype,shape=shape,order=order,offset=offset,mode='r')
        return self.arrays[ref]


def prepare(source,folder):
    source=Path(source);folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    stat=source.stat();identity=dict(source=str(source.resolve()),size=stat.st_size,mtime_ns=stat.st_mtime_ns)
    receipt=folder/'source.json'
    if receipt.exists() and json.loads(receipt.read_text('utf8'))==identity:return
    with source.open('rb') as stream:bundle=DiskBuffers(stream,folder).load()
    with (folder/'metadata.tmp').open('wb') as stream:ArrayReferences(stream,protocol=5).dump(bundle)
    (folder/'metadata.tmp').replace(folder/'metadata.pkl')
    receipt.write_text(json.dumps(identity,indent=2),encoding='utf8')


def load(folder):
    folder=Path(folder)
    with (folder/'metadata.pkl').open('rb') as stream:return MappedReferences(stream,folder).load()
