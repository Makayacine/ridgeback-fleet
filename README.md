# Ridgeback Logistics: fleet data assessment

Create a GitHub repo from the contents of this folder and do all your work there. Fill in the links below before you submit. The full brief came with the email you received.

| Item | Link |
| --- | --- |
| Live app | |
| Walkthrough video | |
| Solution design diagram | `docs/...` |

## Checklist

- [x] **Task 1.** Cleaning code and a data model
- [x] **Task 2.** Ingestion pipeline in `pipeline/`, including exported n8n workflow JSON if you used n8n
- [ ] **Task 3.** Hosted dashboard and chat in `app/`, and `docs/chat_results.md` with 5 test questions and the answers
- [ ] **Task 4.** Solution design diagram in `docs/`, as the source file and a PNG or PDF
- [ ] No API keys in the repo or in front-end code
- [ ] The sections below are filled in

## Repo layout

```
.github/workflows/
  pipeline.yml       runs the tests, then the pipeline, on GitHub Actions
data/
  incoming/          7 daily telemetry files (don't edit these)
  machine_list.csv   one row per machine
docs/
  fields_glossary.md what each column means
  chat_results.md    your chat test results (Task 3)
pipeline/
  clean.py           cleaning rules: raw rows in, clean tables and rejected rows out
  ingest.py          loads new files into Postgres and rebuilds the clean tables
  schema.sql         DDL for every table
tests/
  test_clean.py      one test per fault found in the files
app/                 your dashboard and chat (Task 3)
```

## How to run the pipeline

You need Python 3.12 or later and a Postgres database (I used Neon's free tier).

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env        # then set DATABASE_URL in .env
.venv\Scripts\python -m pytest
.venv\Scripts\python -m pipeline.ingest
```

`pipeline.ingest` creates the tables, loads every file in `data/incoming/` that it hasn't seen before, and rebuilds the clean tables. Each run is one transaction, so a failed run leaves the database as it was.

- Files are recognised by their SHA-256 hash in `ingest_log`. The first run loaded all 7 files. A second run loads nothing new: it skips them and rebuilds the same tables.
- A file re-sent with the same name but new content replaces the earlier copy.
- The clean tables are rebuilt from `raw_telemetry` on every run, so a change to a cleaning rule applies to all history.

### In GitHub Actions

[`.github/workflows/pipeline.yml`](.github/workflows/pipeline.yml) runs the tests and then `pipeline.ingest` on every push to `main` that changes `data/`, `pipeline/`, `tests/` or `requirements.txt`. It can also be started by hand from the Actions tab. A new daily file is delivered by committing it to `data/incoming/`.

- The database URL comes from the repository secret `DATABASE_URL`, never from the code.
- If a test fails, nothing is loaded.
- Only one load runs at a time. A push during a load waits for it to finish.
- I used GitHub Actions rather than n8n because the files arrive in this repo, and Actions runs next to the code and its tests.

### Data quality

Every run ends with a data-quality summary: what it loaded, the size of each table, and one row per delivered file. The per-file rows are also saved as the `file_quality` table for the dashboard. In GitHub Actions the summary appears on the run's page. A second run over the 7 delivered files prints:

```
- skipped 7 files already loaded
- raw 5176 -> machines 31, readings 5093, machine_daily 153, driver_daily 350, rejected_rows 83, file_quality 7
```

| source_file | lines | readings | duplicates | rejected | late_rows | day_first_dates | drivers_filled | counter_resets |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-09-08_DailyTelemetryData.csv | 950 | 936 | 14 | 0 | 0 | 0 | 11 | 0 |
| 2026-09-09_DailyTelemetryData.csv | 979 | 957 | 22 | 0 | 3 | 0 | 15 | 2 |
| 2026-09-10_DailyTelemetryData.csv | 987 | 973 | 14 | 0 | 0 | 0 | 11 | 0 |
| 2026-09-11_DailyTelemetryData.csv | 939 | 926 | 13 | 0 | 0 | 939 | 14 | 0 |
| 2026-09-12_DailyTelemetryData.csv | 816 | 802 | 12 | 2 | 0 | 0 | 8 | 0 |
| 2026-09-13_DailyTelemetryData.csv | 397 | 392 | 5 | 0 | 0 | 0 | 5 | 0 |
| 2026-09-14_DailyTelemetryData.csv | 108 | 107 | 1 | 0 | 0 | 0 | 2 | 0 |
| total | 5176 | 5093 | 81 | 2 | 3 | 939 | 66 | 2 |

Rejected for other reasons: 1 repeated header line, 1 wrong number of fields (truncated line)

Not in machine_list.csv: FBA37633406217

Listed but never reported: P57083

Reported away from its assigned branch: R88897

- `lines` = `readings` + `duplicates` + `rejected` for every file. A check constraint on `file_quality` enforces it.
- `late_rows` are readings from before the day the file covers. Each file holds the day before its date.
- `day_first_dates` are lines dated `dd/mm/yyyy`.
- `drivers_filled` are readings whose blank driver was filled from that session's Driver Change.
- `counter_resets` are restarts of the RunHours counter. That machine-day's run hours are a lower bound.

## Model used and why

_Which model or models you used through OpenRouter, and why._

## Data model

Two layers, all DDL in [`pipeline/schema.sql`](pipeline/schema.sql).

```mermaid
erDiagram
    ingest_log ||--o{ raw_telemetry : "file_name = source_file"
    raw_telemetry ||--o| readings : "kept"
    raw_telemetry ||--o| rejected_rows : "or rejected"
    machines ||--o{ readings : ref_no
    machines ||--o{ machine_daily : ref_no
    machines ||--o{ driver_daily : ref_no
    file_quality ||--|{ raw_telemetry : source_file

    ingest_log { text sha256 PK
                 text file_name
                 int raw_rows }
    raw_telemetry { text source_file PK
                    int source_line PK
                    smallint n_fields
                    text all_7_columns "as delivered" }
    rejected_rows { text source_file PK
                    int source_line PK
                    text reason }
    machines { text ref_no PK
               text branch "assigned"
               text machine_type
               bool in_machine_list }
    readings { text ref_no PK
               timestamp recorded_at PK
               text event_type PK
               text branch "at the time"
               text driver
               bigint counter_seconds
               int run_seconds
               bool counter_reset
               bool is_event
               bool is_safety_event }
    machine_daily { text ref_no PK
                    date day PK
                    text branch
                    numeric run_hours
                    bool counter_reset
                    int safety_events "plus one column per type" }
    driver_daily { date day PK
                   text driver PK
                   text ref_no PK
                   numeric run_hours
                   int safety_events "plus one column per type" }
    file_quality { text source_file PK
                   int lines
                   int readings
                   int duplicates
                   int rejected "plus 4 repair counts" }
```

| Table | Grain | What it's for |
| --- | --- | --- |
| `ingest_log` | one delivered file | Which files are loaded, by hash. |
| `raw_telemetry` | one line of one file | Every line as text, exactly as delivered, so the clean layer can be rebuilt. |
| `rejected_rows` | one rejected line | Why a line didn't become a reading. Every raw line is either a reading or here. |
| `machines` | one machine | The 30 listed machines plus 1 that reports but isn't listed. |
| `readings` | machine × time × event type | Every clean row, including the routine 30-minute updates. `is_event` and `is_safety_event` tell them apart. |
| `machine_daily` | machine × day | Run hours and safety events per type. |
| `driver_daily` | day × driver × machine | Run hours while logged on, and safety events per type. |
| `file_quality` | one delivered file | Lines in, readings kept, lines rejected, and faults repaired. Feeds the dashboard's data-quality panel. |

**Faults found in the files, and what the cleaning does about each.** Every one has a test in `tests/test_clean.py`.

| Fault | Where | Handling |
| --- | --- | --- |
| Columns renamed and reordered (`Branch Name`, `Ref No`) | 2026-09-13 file | Headers are matched on their letters only. An unknown column stops the run. |
| Day-first dates (`10/09/2026 14:19:53`) | 2026-09-11 file | Parsed as ISO 8601 first, then as `dd/mm/yyyy`. The file holds 10 September, which confirms day-first. |
| Header repeated mid-file, and a truncated last line | 2026-09-12 file, lines 422 and 817 | Rejected, with the reason. |
| 81 duplicate rows: 73 inside a file, 8 re-sent the next day | all files | One row kept per machine × time × event type, from the earliest file. The rest are rejected as "duplicate of file, line". |
| Late rows: the 2026-09-09 file carries rows from 7 September | 2026-09-09 file | Kept. The day comes from the timestamp, not the file name. Eight are duplicates and 3 are new. |
| Padded RefNos, ALL CAPS and double-spaced names (`ASHWIN DANIELS`, `Ridgeback  Harbour `) | all files and `machine_list.csv` | Trimmed, spaces collapsed, all-caps text put in title case, `Ridgeback ` prefix removed. |
| 67 blank drivers after a Driver Change | all files | Filled with the driver who logged on in that power-up session. Power Up rows stay blank, because nobody is logged on yet. One of the 67 lines is a duplicate, so 66 readings are filled. |
| Rows out of time order | all files | Sorted per machine before anything is calculated. |
| RunHours counter resets (FBA33639374813 twice on 8 September) | 2026-09-09 file | A drop of more than an hour is a reset. That interval counts 0 and the day is flagged `counter_reset`. A naive max − min would give that machine 5,508 hours in one day. |
| 27 shift-change rows still carry the outgoing driver, with a small RunHours dip | every weekday shift change, between 14:00 and 15:00 | A dip of up to an hour counts 0. The row keeps the driver it names. See the run-time rule under Assumptions. |
| FBA37633406217 reports but isn't in `machine_list.csv` | 2026-09-14 file | Added to `machines` with `in_machine_list = false`, as a Forklift (every listed `FBA` machine is a forklift) at the branch it reported from. |
| P57083 never reports | `machine_list.csv` | Kept in `machines`. It has no readings. |
| R88897 (Northgate) reported from Riverside on 10 and 11 September | 2026-09-11 and 09-12 files | `machines.branch` is the assigned branch. `readings.branch` and `machine_daily.branch` are where it actually was. |

## Assumptions

- **Run time.** A machine's run time over a period is the sum of the rises in its RunHours counter, in time order. Small dips (up to an hour) are stale readings and add nothing. Bigger drops are counter resets: the interval across a reset adds nothing, because the counter didn't restart at 0 (FBA33639374813 read 2,715 s thirty minutes after one), so that day's run hours are a lower bound. This gives 2.4 to 12.7 run hours per machine per day.
- **Which driver ran the machine.** Run time between two readings belongs to whoever was logged on at the earlier reading. So the run time just before a shift-change Power Up goes to the outgoing driver, not to nobody. Safety events belong to the driver named on their own row, which keeps the stale shift-change rows with the outgoing driver.
- **Events.** The routine `Unit (Time/GPS) Update Level` rows are kept as readings, because their RunHours is valid, but they are not events. Safety events are Impact, Harsh Braking, Harsh Acceleration, Speeding and Excess Idle. Power Up and Driver Change are events, but not safety events.
- **Duplicates.** Two rows with the same machine, time and event type are the same event, whatever else differs.
- **Days.** A reading belongs to the calendar day of its timestamp, in SAST. Timestamps are stored without a time zone.

## AI tools used

- **Claude Code** (Anthropic): profiling the files, writing the cleaning code, tests, SQL, pipeline and GitHub Actions workflow, and drafting this README. I reviewed the output, and every fault and count above was checked by running the code against the files.

## What I would do next

- **Alert when a file is missing.** The pipeline runs when a file arrives, so it can't notice one that never does. A scheduled check at 06:00 SAST would raise an alert if that morning's file isn't in.
- **Turn the run red on a bad file.** A file that is mostly rejected still loads, and only the summary shows it. Its raw lines are kept, so fixing the rule and re-running recovers them. A limit on `rejected` per file would fail the run so that someone looks.
- **Rebuild only the days a new file touches.** Every run rebuilds the clean tables from all of `raw_telemetry`. That takes about 10 seconds for this week's 5,176 lines, and the time grows with history.
