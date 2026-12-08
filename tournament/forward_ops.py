"""The live publication window and small SQLite snapshots of irreplaceable forecasts."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3
import tempfile

TZ = timezone(timedelta(hours=8))
BACKUP_DIRS = (Path('E:/XUNTIAN/backup'), Path('C:/Users/Utsusemi/XuntianBackup'))


def closing_window(day):
    start = datetime.fromisoformat(day + 'T20:10:00+08:00')
    return start, start.replace(hour=9, minute=0) + timedelta(days=1)


def require_window(day, now):
    start, end = closing_window(day)
    if not start <= now < end:
        raise ValueError('真实出题只在信号日20:10至次日09:00前，逾期不补预测')


def running_daily():
    """Inspect the original worker before starting recovery; psutil is in the data runtime."""
    import psutil
    own = psutil.Process()
    ignored = {own.pid, *(p.pid for p in own.parents())}
    root = Path(__file__).resolve().parent
    scripts = {root/'tournament.py', root.parent/'private/research/market-patterns-20261105/run_j_daily.py'}
    for process in psutil.process_iter(['pid', 'cmdline']):
        args = process.info['cmdline'] or []
        if process.pid in ignored or '--recover' in args:
            continue
        try:
            for arg in args:
                if Path(arg).name not in ('tournament.py', 'run_j_daily.py'):
                    continue
                path = Path(arg)
                if not path.is_absolute():path = Path(process.cwd())/path
                if path.resolve() in scripts and (path.name == 'run_j_daily.py' or 'daily' in args):
                    return process.pid
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return None


def backup_forward(db, day, directories=None):
    """Read one database snapshot, project forward rows, then use SQLite's backup API."""
    directories = BACKUP_DIRS if directories is None else tuple(map(Path, directories))
    filters = {
        'questions': "mode='forward'", 'forecasts': "mode='forward'",
        'daily_runs': "mode='forward'", 'forecasters': '1', 'daily_recovery': '1',
        'p1_model_calls': "day IN (SELECT day FROM questions WHERE mode='forward' "
                          "UNION SELECT day FROM daily_runs WHERE mode='forward')",
    }
    counts = {}; paths = []
    with closing(sqlite3.connect(':memory:')) as snapshot:
        # Explicit BEGIN makes all SELECTs see the same committed WAL snapshot.
        with db:
            db.execute('BEGIN')
            for table, where in filters.items():
                schema = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                if schema is None:
                    continue
                snapshot.execute(schema[0])
                rows = db.execute(f'SELECT * FROM {table} WHERE {where}').fetchall()
                if rows:
                    marks = ','.join('?' for _ in rows[0])
                    snapshot.executemany(f'INSERT INTO {table} VALUES({marks})', rows)
                counts[table] = len(rows)
        snapshot.commit()
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / ('forward-' + day.replace('-', '') + '.sqlite')
            with tempfile.NamedTemporaryFile(prefix=target.stem + '-', suffix='.tmp', dir=directory, delete=False) as handle:
                temp = Path(handle.name)
            try:
                with closing(sqlite3.connect(temp)) as destination:
                    snapshot.backup(destination)
                    if destination.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise RuntimeError(f'前向备份不可读: {target}')
                    if any(destination.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] != n for table, n in counts.items()):
                        raise RuntimeError(f'前向备份记录不全: {target}')
                temp.replace(target)
                paths.append(str(target))
            finally:
                temp.unlink(missing_ok=True)
        # Retain older complete files if either destination failed.
        for directory in directories:
            old = sorted(p for p in directory.glob('forward-*.sqlite') if re.fullmatch(r'forward-\d{8}\.sqlite', p.name))
            for path in old[:-30]:
                path.unlink()
    return dict(paths=paths, rows=counts)
