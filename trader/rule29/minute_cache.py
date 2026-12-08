"""Reuse already read native/scoring packets across rolling parameter accounts."""
from copy import deepcopy
import os
from pathlib import Path
import pickle

from training_account import Minutes,TRAIN


class CachedMinutes(Minutes):
    def __init__(self,b,cutoff,*,date_range=TRAIN,cache_dir=None):
        super().__init__(b,cutoff,date_range=date_range)
        self.cache_root=Path(cache_dir)/cutoff.strftime('%Y%m%dT%H%M%S%f') if cache_dir else None
        if self.cache_root:self.cache_root.mkdir(parents=True,exist_ok=True)

    def read(self,symbol,t):
        day=self.b['days'][t]
        if not self.reader.date_range[0]<=day<=self.reader.date_range[1]:raise ValueError('Declared research source boundary')
        if self.cache_root is None:return super().read(symbol,t)
        path=self.cache_root/day/(symbol+'.pkl')
        if path.exists():
            with path.open('rb') as stream:native,scores,audit=pickle.load(stream)
            self.audit.append(audit)
            return native,scores
        native,scores=super().read(symbol,t)
        path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.'+str(os.getpid())+'.tmp')
        try:
            with tmp.open('wb') as stream:pickle.dump((native,scores,deepcopy(self.audit[-1])),stream,protocol=pickle.HIGHEST_PROTOCOL)
            try:os.link(tmp,path)
            except FileExistsError:
                # Another worker published this immutable key while we read it.
                # Never replace a packet which Windows readers may have open.
                with path.open('rb') as stream:native,scores,audit=pickle.load(stream)
                self.audit[-1]=audit
        finally:tmp.unlink(missing_ok=True)
        return native,scores
