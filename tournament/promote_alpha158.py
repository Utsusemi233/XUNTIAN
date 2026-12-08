"""Extract the installed Qlib Alpha158 expressions for actual resolved promotion questions only."""
import os
from concurrent.futures import ProcessPoolExecutor
import sqlite3

os.environ.setdefault("OMP_NUM_THREADS","1")
os.environ["OPENBLAS_NUM_THREADS"] = "1"
import pandas as pd
from long_inputs import HERE, DATA, PROVIDER


def init_worker():
    import qlib
    qlib.init(provider_uri=str(PROVIDER),kernels=1,expression_cache=None,dataset_cache=None,logging_level=40)


def extract(batch):
    from qlib.contrib.data.loader import Alpha158DL
    from qlib.data import D
    fields, names = Alpha158DL.get_feature_config()
    rows = []
    for symbol, issue_days in batch:
        dates = pd.to_datetime(issue_days)
        x = D.features([symbol],fields,start_time=dates.min(),end_time=dates.max())
        if x.empty:
            continue
        x = x.droplevel("instrument").reindex(dates)
        x.columns = names
        x.insert(0,"day",issue_days)
        x.insert(1,"subject",symbol)
        rows.append(x)
    return pd.concat(rows,ignore_index=True) if rows else pd.DataFrame()


def main():
    import pyarrow as pa
    import pyarrow.parquet as pq
    with sqlite3.connect(f"file:{(HERE/'tournament.sqlite').as_posix()}?mode=ro",uri=True) as db:
        q = pd.read_sql_query("""SELECT day,subject FROM questions WHERE mode='replay' AND
            template='promote' AND status='resolved' AND resolve_date<='2026-10-30' ORDER BY subject,day""",db)
    items = list(q.groupby("subject").day.agg(list).items())
    # Interleave instruments to share larger histories between workers.
    batches = [items[i:i+32] for i in range(0,len(items),32)]
    target = DATA/"promote_alpha158.parquet"
    temp = target.with_suffix(".tmp")
    writer = None
    try:
        with ProcessPoolExecutor(max_workers=min(8,os.cpu_count() or 1),initializer=init_worker) as executor:
            for i,frame in enumerate(executor.map(extract,batches)):
                if frame.empty:
                    continue
                table = pa.Table.from_pandas(frame,preserve_index=False)
                if writer is None:
                    writer = pq.ParquetWriter(temp,table.schema,compression="zstd")
                writer.write_table(table)
                if i%32==0:
                    print(f"Qlib Alpha158 {i+1}/{len(batches)} batches",flush=True)
    finally:
        if writer:
            writer.close()
    temp.replace(target)
    print(target,flush=True)


if __name__=="__main__":
    main()
