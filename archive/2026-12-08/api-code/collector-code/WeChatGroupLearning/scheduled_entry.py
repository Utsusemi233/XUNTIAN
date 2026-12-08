"""任务计划程序的隐藏启动入口，所有输出留在E盘。"""
from datetime import datetime
import os
from pathlib import Path
import runpy
import sys

ROOT=Path(__file__).resolve().parent
os.chdir(ROOT)
os.environ['PYTHONIOENCODING']='utf-8'
os.environ['TEMP']=os.environ['TMP']=str(ROOT/'.cache'/'temp')
log=open(ROOT/'runs'/('scheduled_'+datetime.now().strftime('%Y%m%d')+'.log'),'a',encoding='utf-8',buffering=1)
sys.stdout=sys.stderr=log
print('scheduled_start '+datetime.now().isoformat(),flush=True)
sys.argv=[str(ROOT/'collector.py')]
runpy.run_path(str(ROOT/'collector.py'),run_name='__main__')
print('scheduled_complete '+datetime.now().isoformat(),flush=True)
