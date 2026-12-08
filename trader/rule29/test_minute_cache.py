"""Concurrent immutable cache publication uses complete packets on Windows."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier,get_ident
from types import SimpleNamespace
import os
import unittest
from unittest.mock import patch

from minute_cache import CachedMinutes


class MinuteCacheTests(unittest.TestCase):
    def test_two_publishers_reuse_the_first_complete_packet(self):
        with TemporaryDirectory() as temporary:
            readers=[]
            for _ in range(2):
                reader=CachedMinutes.__new__(CachedMinutes)
                reader.b=dict(days=['2021-01-05']);reader.reader=SimpleNamespace(date_range=('2021-01-01','2021-12-31'))
                reader.cache_root=Path(temporary);reader.audit=[];readers.append(reader)
            barrier=Barrier(2);link=os.link
            def publish(source,target):
                barrier.wait(timeout=10);link(source,target)
            def read_native(reader,symbol,t):
                reader.audit.append(dict(publisher=get_ident()))
                return dict(symbol=symbol),dict(buy='fixed',sell='fixed')
            with patch('minute_cache.Minutes.read',new=read_native),patch('minute_cache.os.getpid',side_effect=get_ident),patch('minute_cache.os.link',side_effect=publish):
                with ThreadPoolExecutor(2) as pool:
                    output=list(pool.map(lambda reader:reader.read('SH600001',0),readers))
            self.assertEqual(output[0],output[1])
            self.assertEqual(readers[0].audit,readers[1].audit)
            self.assertEqual(list(Path(temporary).rglob('*.tmp')),[])


if __name__=='__main__':unittest.main()
