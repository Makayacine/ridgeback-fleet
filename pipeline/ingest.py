"""Load new files from data/incoming into Postgres, then rebuild the clean tables.

    python -m pipeline.ingest

Reads DATABASE_URL from the environment or from .env. The whole run is one
transaction: if anything fails, the database is left as it was. After the
commit it prints a data-quality summary, and in GitHub Actions it also writes
the summary to the run's page.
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
CLEAN_TABLES = ["machines", "readings", "machine_daily", "driver_daily", "rejected_rows",
                "file_quality"]  # FK order


def copy_df(cur, table, df):
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False)  # empty field -> NULL
    with cur.copy(f"copy {table} ({', '.join(df.columns)}) from stdin (format csv)") as cp:
        cp.write(buf.getvalue())


def markdown_table(df):
    rows = [list(df.columns), ["---"] * df.shape[1], *df.astype(str).values.tolist()]
    return "\n".join("| " + " | ".join(row) + " |" for row in rows)


def summary(notes, tables):
    """What the run loaded, data quality per file, and machines that don't match machine_list.csv."""
    q = tables["file_quality"]
    q = pd.concat([q, q.sum(numeric_only=True).to_frame().T.assign(source_file="total")])
    reasons = tables["rejected_rows"].reason
    other = reasons[~reasons.str.startswith("duplicate of")].value_counts()
    m = tables["machines"]
    d = tables["machine_daily"].merge(m, on="ref_no", suffixes=("", "_assigned"))
    machines = {
        "Not in machine_list.csv": m.ref_no[~m.in_machine_list],
        "Listed but never reported": m.ref_no[~m.ref_no.isin(tables["readings"].ref_no)],
        "Reported away from its assigned branch": d.ref_no[d.branch != d.branch_assigned],
    }
    return "\n\n".join([
        "## Pipeline run",
        "\n".join(f"- {note}" for note in notes),
        "### Data quality by file",
        markdown_table(q),
        "Rejected for other reasons: " + (", ".join(f"{n} {reason}" for reason, n in other.items()) or "none"),
        *(f"{label}: {', '.join(sorted(set(refs))) or 'none'}" for label, refs in machines.items()),
    ])


def main():
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set: put it in .env, or in the repo's Actions secrets.")
    notes, skipped = [], 0
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute(SCHEMA.read_text())
        loaded = {sha for (sha,) in cur.execute("select sha256 from ingest_log")}
        for path in sorted(INCOMING.glob("*.csv")):
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if sha in loaded:
                skipped += 1
                continue
            rows = pd.DataFrame(read_raw(path))
            # A re-sent file with the same name replaces the earlier copy.
            cur.execute("delete from raw_telemetry where source_file = %s", (path.name,))
            copy_df(cur, "raw_telemetry", rows)
            cur.execute("insert into ingest_log (sha256, file_name, raw_rows) values (%s, %s, %s)",
                        (sha, path.name, len(rows)))
            notes.append(f"loaded {path.name}: {len(rows)} lines")
        notes.append(f"skipped {skipped} files already loaded")

        cur.execute("select * from raw_telemetry order by source_file, source_line")
        raw = pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])
        tables = clean(raw, pd.read_csv(MACHINE_LIST, dtype=str))
        for name in CLEAN_TABLES:
            copy_df(cur, name, tables[name])
        notes.append(f"raw {len(raw)} -> " + ", ".join(f"{n} {len(tables[n])}" for n in CLEAN_TABLES))

    report = summary(notes, tables)  # only reached once the transaction has committed
    print(report)
    if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(step_summary, "a", encoding="utf-8") as f:
            f.write(report + "\n")


if __name__ == "__main__":
    main()
