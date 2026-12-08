"""Use a training fold's saved choice; never rank examination returns here."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import json

TZ=timezone(timedelta(hours=8))
AUTHORIZATION=Path(__file__).resolve().parent.parent/'notes/测试设计/总监督指令.md'
FITS=Path(__file__).resolve().parent/'rule29/daily_exam_v1/fits.json'


def read(day,cutoff,*,fits=FITS):
    cutoff=datetime.fromisoformat(cutoff) if isinstance(cutoff,str) else cutoff
    path=Path(fits)
    if not path.exists():return None
    # The appendix's title is 01:10; its actual local arrival was earlier.
    available=datetime.fromtimestamp(max(path.stat().st_mtime,AUTHORIZATION.stat().st_mtime),TZ)
    if available>cutoff:return None
    rows=json.loads(path.read_text('utf-8-sig'))
    rows=[r for r in rows if r['train_end']<day and r['test_start']<=day]
    if not rows:return None
    row=max(rows,key=lambda r:(r['train_end'],r['test_start']))
    return dict(parameter_id=row['selected_parameter_id'],parameters=row['parameters'],
        fold=row['fold'],train_start=row['train_start'],train_end=row['train_end'],
        fits_source=str(path),available_at=available.isoformat(),
        basis='附表四第2节：最近可用三年训练折的已存选择；未比较考试收益',
        version='original_daily_fit_pending_revised_training')
