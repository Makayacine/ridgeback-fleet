"""Load new files from data/incoming into Postgres, then rebuild the clean tables.

    python -m pipeline.ingest

Reads DATABASE_URL from the environment or from .env. The whole run is one
transaction: if anything fails, the database is left as it was.
"""
import hashlib
import io
import os
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv

from pipeline.clean import clean, read_raw

ROOT = Path(__file__).resolve().parents[1]
INCOMING = ROOT / "data" / "incoming"
MACHINE_LIST = ROOT / "data" / "machine_list.csv"
SCHEMA = Path(__file__).with_name("schema.sql")
CLEAN_TABLES = ["machines", "readings", "machine_daily", "driver_daily", "rejected_rows"]  # FK order


def copy_df(cur, table, df):
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False)  # empty field -> NULL
    with cur.copy(f"copy {table} ({', '.join(df.columns)}) from stdin (format csv)") as cp:
        cp.write(buf.getvalue())


def main():
    load_dotenv(ROOT / ".env")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute(SCHEMA.read_text())
        loaded = {sha for (sha,) in cur.execute("select sha256 from ingest_log")}
        for path in sorted(INCOMING.glob("*.csv")):
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if sha in loaded:
                continue
            rows = pd.DataFrame(read_raw(path))
            # A re-sent file with the same name replaces the earlier copy.
            cur.execute("delete from raw_telemetry where source_file = %s", (path.name,))
            copy_df(cur, "raw_telemetry", rows)
            cur.execute("insert into ingest_log (sha256, file_name, raw_rows) values (%s, %s, %s)",
                        (sha, path.name, len(rows)))
            print(f"loaded {path.name}: {len(rows)} lines")

        cur.execute("select * from raw_telemetry order by source_file, source_line")
        raw = pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])
        tables = clean(raw, pd.read_csv(MACHINE_LIST, dtype=str))
        for name in CLEAN_TABLES:
            copy_df(cur, name, tables[name])
        print(f"raw {len(raw)} -> " + ", ".join(f"{n} {len(tables[n])}" for n in CLEAN_TABLES))


if __name__ == "__main__":
    main()
