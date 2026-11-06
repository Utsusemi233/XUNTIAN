"""每日免费数据入口；模型标注另走质量关，不影响采集。"""
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve().parent
VOICE_PYTHON='E:/XUNTIAN/workspace/private/runtime/video-learning-20261025/Scripts/python.exe'


def main():
    steps=[(sys.executable,'capture.py'),
           (sys.executable,'data_pipeline.py','indices'),
           (sys.executable,'fetch_concepts.py'),
           (sys.executable,'data_pipeline.py','state'),
           (VOICE_PYTHON,'media.py','voice'),
           (sys.executable,'label_days.py','teach')]
    failures=[]
    for python,script,*arguments in steps:
        result=subprocess.run([python,'-X','utf8',str(HERE/script),*arguments])
        if result.returncode:
            failures.append(script)
    # The market owner produces the observations. Consume them on the existing
    # daily schedule, including days when the separate paid model step fails.
    from learning_followups import consume
    try:
        print(consume(HERE.parent/'trader/带教/J解读本.md'),flush=True)
    except (OSError,ValueError):
        failures.append('learning_followups')
    if failures:
        raise RuntimeError('未完成的数据步骤：'+','.join(failures))


if __name__=='__main__':
    main()
