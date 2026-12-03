"""The chat agent: Claude Haiku 5.5 through OpenRouter, with one read-only SQL tool.

If OpenRouter won't run Haiku (the key's account is out of credit, or the model is down),
each model call falls back to a free model.

The real guard is the database role in reader_role.sql: app_reader can only SELECT.
run_sql adds a read-only transaction, a 5-second timeout, one statement per call and a row cap.
Needs OPENROUTER_API_KEY and READONLY_DATABASE_URL in the environment.
"""
import csv
import io
import os
from pathlib import Path

import psycopg
from langchain.agents import create_agent
from langchain.agents.middleware import ModelFallbackMiddleware
from langchain_openrouter import ChatOpenRouter

ROOT = Path(__file__).resolve().parents[1]
MODEL = "anthropic/claude-haiku-5.5"
FREE_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
MAX_ROWS = 200

SYSTEM_PROMPT = f"""You answer questions about Ridgeback Logistics' fleet of forklifts, reach trucks and \
pallet trucks, using its telemetry database (PostgreSQL).

How to work:
- Get every number from the database with the run_sql tool. Never estimate or invent figures.
- Prefer the summary tables: machine_daily for run hours and safety events per machine per day, \
driver_daily for the same per driver. Use readings for individual events and times.
- Aggregate in SQL. A result stops at {MAX_ROWS} rows.
- If a query fails, read the error, fix the query and try again.

What the data means:
- Dates like "last week" or "yesterday" are relative to the latest day in the data \
(max(day) from machine_daily), not today's date. A date without a year is in the data's year. \
Times are local time (SAST).
- Branches are Airport, Harbour, Northgate and Riverside, with no "Ridgeback" prefix.
- Run hours come from run_hours in machine_daily or driver_daily. Never subtract counter_seconds values: \
the counter sometimes restarts. When counter_reset is true, that day's run hours are a lower bound, so say so.
- Safety events are Impact, Harsh Braking, Harsh Acceleration, Speeding and Excess Idle. The routine \
'Unit (Time/GPS) Update Level' rows are not events (readings.is_event is false). Power Up and Driver Change \
are events, but not safety events.
- To compare branches, machines or drivers fairly, use safety events per 100 run hours: \
100 * sum(safety_events) / sum(run_hours).
- machines.branch is where a machine is assigned. readings.branch and machine_daily.branch are where it \
actually was at the time.
- A driver's run hours are the time a machine ran while they were logged on.

How to answer:
- Lead with the answer in one or two sentences, with the numbers. Use a short table to list several items.
- Round hours and rates to one decimal place.
- State only what the query results show. Refer to drivers by name, not as he or she.
- If the data can't answer the question, say so, and say what it can tell instead.

The database schema, with a comment on each column:

{(ROOT / "pipeline" / "schema.sql").read_text()}"""


def run_sql(query: str) -> str:
    """Run one read-only PostgreSQL SELECT on the fleet database. Returns the rows as CSV, at most 200."""
    query = query.strip().rstrip(";")
    try:
        with psycopg.connect(os.environ["READONLY_DATABASE_URL"], connect_timeout=30) as conn:
            conn.read_only = True
            conn.execute("set local statement_timeout = '5s'")
            # Inside a subquery, a second statement or a write is a syntax error.
            cur = conn.execute(f"select * from (\n{query}\n) as q limit {MAX_ROWS + 1}")
            rows = cur.fetchall()
            header = [c.name for c in cur.description]
    except psycopg.Error as e:
        return f"error: {e}"
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([header, *rows[:MAX_ROWS]])
    if len(rows) > MAX_ROWS:
        out.write(f"(stopped at {MAX_ROWS} rows: aggregate or filter instead)\n")
    return out.getvalue()


def chat_model(name):
    return ChatOpenRouter(
        model=name, app_title="Ridgeback fleet chat",
        max_tokens=4096,  # OpenRouter holds credit for the worst case; unset, that is the model's 128K maximum
        timeout=60_000, max_retries=1)  # ms; each retry allows ~150 s of backoff, not 300


def make_agent():
    return create_agent(chat_model(MODEL), tools=[run_sql], system_prompt=SYSTEM_PROMPT,
                        middleware=[ModelFallbackMiddleware(chat_model(FREE_MODEL))])
