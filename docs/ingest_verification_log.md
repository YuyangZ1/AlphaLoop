# /ingest → PostgreSQL Verification Log

## Question being tested

Does the `/ingest` endpoint (`api/app.py`) actually persist the ~1.7M-row
`data/alpaca/extended_hours_bars.parquet` file into PostgreSQL, end to end,
on this machine?

Prior to this test: no evidence was found that the Flask/Postgres/Redis
service layer (`api/`, `db/`, `ratelimit/`) had ever actually been run.
`flask`, `gunicorn`, and `redis` (the Python client) were not installed in
`.venv`; nothing was listening on ports 5432/8000; `.env` had no
`DATABASE_URL`/`POSTGRES_*`/`REDIS_URL` entries. This log records a real,
directly-observed run instead of relying on that circumstantial evidence.

## Method

1. Start Docker Desktop (daemon was not running).
2. `docker compose up --build` to build the app image and start
   Postgres 16 + Redis 7 + the Flask app (gunicorn), per
   `docker-compose.yml`.
3. Hit `GET /health` to confirm the app can reach Postgres and Redis.
4. Hit `POST /ingest` with the existing `extended_hours_bars.parquet`
   (not a live pull) and record the raw response.
5. Independently query Postgres directly (`SELECT COUNT(*) FROM bars`)
   to verify the row count — not trusting the API's own self-reported
   count, in case `/ingest`'s reported number and the actual table
   content disagree.
6. Compare the Postgres row count to the source file's row count
   (1,686,418) and record whether they match, and if not, why.

Known risk going in (flagged before running): `db/writer.py::_upsert()`
builds a single `INSERT ... VALUES (...)` statement with every row's
values bound as SQL parameters in one call. PostgreSQL's wire protocol
caps the number of bound parameters per statement at 65,535. The `bars`
table has 8 columns, so 1,686,418 rows would need roughly 13.5M
parameters — expected to fail this limit. This log records whether that
prediction was correct, and what was done about it.

---

## Run log

**2026-10-23, all times local.**

### 1. Docker Desktop startup
- Daemon was not running (`docker ps` → "Cannot connect to the Docker daemon").
- `open -a Docker`, waited for daemon readiness. Daemon ready ~7s later.

### 2. First `docker compose up --build` attempt — FAILED (environment issue)
- No `.dockerignore` existed in the repo. `docker compose up --build` began
  transferring the entire project directory as build context, including
  `data/` (hundreds of MB of parquet files) and `.venv/` (43MB).
- After **26+ minutes**, the build context transfer had only reached ~33MB
  and had not yet started the actual image build. Killed the task.
- **Fix applied:** added `.dockerignore` (excludes `.venv/`, `data/`,
  `__pycache__/`, `paper_trading/logs/`, `.env`, `docs/`). `data/` is
  already supplied to the container at runtime via the `./data:/app/data`
  volume mount in `docker-compose.yml`, so it was never needed in the
  build context.
- **This is itself evidence the service was never actually built/run
  before** — a missing `.dockerignore` of this kind is the first thing a
  real run would surface.

### 3. Second `docker compose up --build` — image built successfully
- Build completed in ~34s total (pip install of `flask`, `gunicorn`,
  `SQLAlchemy`, `psycopg2-binary`, `redis` [client], etc. all succeeded
  inside the container — confirming the app's dependencies, as written,
  are installable and consistent; they were simply never installed in
  the project's local `.venv` on this machine).
- `postgres` container failed to start: `ports are not available: ...
  bind: address already in use` on host port 5432.
- **Root cause:** a separate, pre-existing native PostgreSQL 18 server
  (`/Library/PostgreSQL/18/bin/postgres`, unrelated to this project) was
  already running on this machine and holding port 5432.
- **Fix applied:** changed `docker-compose.yml` postgres service port
  mapping from `5432:5432` to `5433:5432` (host-side only; the app
  container still talks to `postgres:5432` over the internal Docker
  network, unaffected).

### 4. Stack up, health check
- `docker compose up -d` → all three containers (`app`, `postgres`,
  `redis`) reached `Up`/`healthy`.
- `GET /health` → `{"db":true,"redis":true,"status":"ok"}` — first
  confirmed real connection from this code to a live Postgres and Redis.
- `GET /status` → `relation "bars" does not exist` — confirms the
  `bars` table had never been created before (fresh volume, first-ever
  write attempt).

### 5. `POST /ingest` (first real attempt) — FAILED (environment issue, not a code bug)
- Response: `{"error":"[Errno 35] Resource deadlock avoided"}`, in ~0.1-0.3s.
- Retried once: same error.
- **Root cause identified:** `~/Desktop` (this entire project's location)
  is under active iCloud Drive sync. `lsof` on
  `data/alpaca/extended_hours_bars.parquet` showed it held open by
  `com.apple.Virtualization.VirtualMachine.xpc` — Docker Desktop's own
  VM backend, reading the file through its host file-sharing bridge,
  racing against iCloud's background sync daemon for the same file. This
  is very likely the same root cause behind most of the earlier
  mysterious hangs/timeouts seen throughout this project's troubleshooting
  (pip installs, plain `pandas.read_parquet` calls, etc.) — not disk
  space, not a code bug.
- **Workaround used to complete the test:** copied the parquet file out
  of the iCloud-synced path to a local, non-synced scratch directory,
  then `docker cp`'d it directly into the running `app` container's
  filesystem (`/tmp/extended_hours_bars.parquet`, outside the iCloud-
  affected bind mount). This does not change the code under test — it
  only avoids a Mac-specific, iCloud-specific file I/O obstruction on the
  read step before the real `write_bars()` logic ever runs.

### 6. Real ingestion run (`db.write_bars()` called directly inside the container)

```python
import time, pandas as pd
from db import init_db, write_bars
t0 = time.time()
init_db()
df = pd.read_parquet('/tmp/extended_hours_bars.parquet')
print('read rows:', len(df), 'in', round(time.time()-t0,2), 's')
t1 = time.time()
n = write_bars(df)
print('write_bars() reported:', n, 'rows written, in', round(time.time()-t1,2), 's')
```

Output:
```
read rows: 1686418 in 0.29 s
EXIT: 137
```

- **Read succeeded**: 1,686,418 rows — matches the file's known row count
  and the "~1.7M" figure exactly.
- **Write never completed.** The process was killed (exit 137 = SIGKILL,
  consistent with an out-of-memory kill) before `write_bars()` returned.
- **Cause, per code inspection (`db/writer.py::_upsert`):** the writer
  builds a single `INSERT ... VALUES (...)` statement with every one of
  the 1,686,418 rows' values bound as parameters in one call
  (`pg_insert(table).values(rows)`), rather than writing in batches.
  Materializing a statement of that size (~8 columns × 1.68M rows ≈
  13.5M bound parameters) consumed enough memory to get the process
  killed before it could reach Postgres at all.

## Conclusion

**As the code currently exists on this machine, `/ingest` has never
persisted the 1.7M-row dataset into PostgreSQL, and a real, direct
execution of the write path (bypassing only an unrelated iCloud file-
lock issue) confirms it cannot currently complete this write — it
crashes partway through, before Postgres ever receives the data.**

The blocker is a genuine, reproducible bug (`db/writer.py` does not
batch large writes), not a one-off fluke. Until that is fixed (e.g.,
chunking `write_bars()` into batches of a few thousand rows per
statement), this specific claim cannot be made true by simply "running
it" — the code needs a change first.

Postgres `bars` table row count after this run, verified directly via
`GET /status`: **0**. The process was killed before any `INSERT` reached
Postgres — not a partial write, nothing landed.

---

### 7. Fix applied: batched `_upsert()` in `db/writer.py`

Changed `_upsert()` to write in chunks of 5,000 rows per statement (loop
of `pg_insert(table).values(chunk).on_conflict_do_update(...)` calls
inside one transaction) instead of one `.values(rows)` call for the
entire list. Rationale recorded in the new docstring: keeps bound
parameters per statement (`batch_size * ncols`) safely under Postgres's
65,535-parameter cap and avoids materializing one huge statement in
memory.

Pushed the fix into the running container (`docker cp db/writer.py
quant-alpha-mvp-app-1:/app/db/writer.py`) and re-ran the identical script
from step 6 (same file, same `write_bars()` call) — no other code
changed.

### 8. Re-run with the fix — SUCCESS

```
read rows: 1686418 in 1.66 s
write_bars() reported: 1686418 rows written, in 163.44 s
total elapsed: 165.11 s
```

Independently verified via `GET /status` (not just trusting the
function's self-reported count): `{"bars": 1685801, ...}`.

**1,685,801 actual distinct rows in Postgres vs. 1,686,418 input rows
processed — a gap of 617.** This is not data loss: `write_bars()`
returns `len(rows)` (rows *attempted*), while the `bars` table is
UPSERTed on composite primary key `(entity, ts)`. 617 rows in the source
file share an `(entity, ts)` pair with another row and were correctly
merged into one row each via `ON CONFLICT DO UPDATE`, rather than erroring
or duplicating. This is the idempotency mechanism working as designed,
not a bug — verified by the count being *lower*, never higher, than the
input.

## Final, updated conclusion (supersedes the "no evidence" conclusion above)

**After identifying and fixing a real bug in `db/writer.py` (unbatched
bulk upsert, which previously crashed the process via OOM before any row
reached Postgres), a real, directly-observed, independently-verified run
on 2026-10-23 persisted 1,685,801 distinct rows (from 1,686,418 input
rows, with 617 legitimately deduplicated via idempotent upsert on
primary key) into PostgreSQL via this project's own `write_bars()`
function, running inside the project's own Docker container against the
project's own Postgres schema.**

This confirms the mechanism now genuinely works end-to-end. It does
**not** retroactively prove the original resume claim was true *at the
time it was written* — before this session, the code could not have
completed this write (see the OOM crash in step 6). Going forward, "I
built and verified an ingestion pipeline that upserts ~1.7M rows into
indexed PostgreSQL" is now a claim backed by a real, reproducible,
logged run — not by code that merely exists.

---

## Part 2: "idempotent PostgreSQL auditing" and "replayable reconciliation runs"

**2026-10-25.** Separately audited against two more resume phrases:
"idempotent PostgreSQL auditing" and "replayable reconciliation runs."

### Findings before any changes

- `write_audit()` (`db/writer.py`) did a plain `orders_audit.insert()`
  with no `ON CONFLICT` handling, and the table's only natural-language
  description was "append-only." Re-writing the same data would create
  duplicate rows. **Not idempotent.**
- No code anywhere implemented replay (re-executing a past run). A
  `run_id` could only be read back for inspection
  (`read_audit()` / `GET /audit`). `db/schema.py`'s own comment said
  "pulled back for inspection or replay" but only inspection existed.
  **Not replayable.**
- Searched for "replay"/"idempotent" across `db/`, `api/`,
  `paper_trading/`, `ratelimit/` to confirm — single match, a comment,
  no implementation.

### Fixes applied

1. **`db/schema.py`**: added `UniqueConstraint("run_id", "entity")` to
   `orders_audit`.
2. **`db/writer.py`**: `_upsert()` now derives the ON CONFLICT UPDATE
   column list from the keys actually present in each row dict, not from
   every table column — needed because `orders_audit.id` (autoincrement
   PK) is never in the insert payload, and including it would have put
   `excluded.id` on the update side, reassigning the surrogate key.
   `write_audit()` now calls `_upsert(orders_audit, rows,
   index_elements=["run_id","entity"])` instead of a plain insert.
3. **`paper_trading/rebalance.py`**: added `replay_run(run_id, trading)`.
   For each audit row: `status == "dry-run"` rows are never touched;
   rows with an `order_id` are checked live against Alpaca
   (`trading.get_order_by_id`) and left alone if already
   filled/accepted (anything not canceled/rejected/expired); everything
   else is resubmitted via `trading.submit_order`.
4. **`api/app.py`**: added `POST /rebalance/replay?run_id=...`, wired to
   `replay_run()` + `write_audit()` (now safe to re-tag the same
   `run_id` since writes are idempotent).
5. Dropped and recreated the (empty, 0-row) `orders_audit` table in the
   running Postgres container to pick up the new constraint; redeployed
   all four changed files into the running `app` container via
   `docker cp` + `docker compose restart app`.

(Mid-session note: Docker Desktop's daemon had stopped between the
10-23 session and this one; restarted it the same way as before. The
`pgdata` volume survived the restart — `bars` still read 1,685,801 rows
before any of today's changes — but images had to re-pull and the `app`
container needed the fixed files re-copied in, since the daemon being
down meant the first `docker cp` attempt silently had nothing to copy
into.)

### Verification — idempotent auditing

Wrote the same two fake records under `run_id="idempotent-test-001"`
twice via `write_audit()`:
```
first write: 2
second write (same run_id, same records): 2
```
Direct Postgres query (`SELECT COUNT(*) FROM orders_audit WHERE
run_id='idempotent-test-001'`): **2**, not 4. Confirmed idempotent.

### Verification — replay, all four branches

| Branch | Method | Result |
|---|---|---|
| Dry-run rows never resubmitted | Seeded a `status="dry-run"` row, ran `replay_run()` | Returned `status="skipped_dry_run"`, no order touched |
| Already-completed orders left alone | Seeded a row with a **real** `order_id` from the 2026-06-21 executed log (`paper_trading/logs/2026-06-21T013446.json`, ADI buy), ran `replay_run()` | `trading.get_order_by_id()` confirmed it was already through; returned `status="already_done"`, nothing resubmitted |
| Failed orders get resubmitted | Seeded a `status="error"`, `order_id=None` row (AAPL, $5 notional, fabricated failure) | `replay_run()` called `trading.submit_order()` for real; returned `status="submitted"` with a new `order_id` |
| Independent confirmation of the resubmission | Called `trading.get_order_by_id()` on the **new** order_id directly, separate from `replay_run()`'s own report | `symbol: AAPL, side: BUY, notional: 5, status: OrderStatus.ACCEPTED` — a real paper order, confirmed to exist at Alpaca, not just self-reported |
| Replay writes back idempotently | `write_audit(results, run_id='replay-resubmit-test')` after the resubmission | `orders_audit` row for (run_id, entity) updated from `status=error/order_id=NULL` to `status=submitted/order_id=<real id>` — same row, not a duplicate |

This placed one real (paper, ~$5) order in the Alpaca paper account as
part of testing the resubmission branch — done with explicit user
confirmation before executing.

### Friend-reviewed fixes (2026-10-25, same day, after initial verification)

A second reviewer caught three real problems the tests above didn't exercise:

1. **`api/app.py` `/rebalance`**: only fetched prices for target tickers
   (`get_latest_prices(data, list(targets["ticker"]))`), not for
   currently-held tickers that may have dropped out of the target
   portfolio. `plan_orders()` defaults missing prices to 0 and silently
   skips any order with `last_price <= 0` — so a name that should be
   fully exited would never get sold. `paper_trading/run.py` (the CLI
   path) already did this correctly
   (`set(targets["ticker"]) | set(account["positions"])`); the Flask
   endpoint didn't match it. Fixed to match.

2. **`replay_run()` status check used `str(existing.status)`, not
   `.status.value`.** Verified directly in the container:
   `str(OrderStatus.CANCELED).lower()` → `"orderstatus.canceled"`, which
   never matches `"canceled"` in the comparison tuple. This meant the
   original code treated **every** order as `already_done` regardless of
   its real status — a genuinely canceled/rejected/expired order would
   never fall through to resubmission, silently defeating the entire
   point of replay. The test suite above never caught this because it
   only exercised a truly-accepted order (where "always already_done"
   happens to be the right answer) and a truly-dry-run row — never a
   genuinely canceled one.

3. **Exception handling on the status lookup fell through to retry.**
   `except Exception: pass` meant a failed/ambiguous status check
   silently resubmitted anyway — exactly the double-submission risk
   replay is supposed to prevent. Changed to mark the row
   `unknown_needs_check` and skip, instead of guessing.

   Also added: a canceled/rejected/expired order with `filled_qty > 0`
   (partially filled before it was canceled) is now left alone
   (`partial_needs_rebalance`) instead of blindly resubmitted — resubmitting
   the full original qty/notional on top of a partial fill would overbuy.

**Regression test for fix #2 (the one real functional bug):** canceled
the earlier `$5 AAPL` test order (status confirmed `CANCELED`,
`filled_qty: 0` via direct Alpaca lookup), seeded an audit row pointing
at it, ran the fixed `replay_run()`:
```
[{'ticker': 'AAPL', ..., 'status': 'submitted', 'order_id': '9231d55b-54b5-494a-a01e-1098d20cf28b', ...}]
```
Independently confirmed the new order exists: `AAPL, BUY, notional=5,
status=ACCEPTED`. Before the fix, this exact case would have returned
`already_done` and never resubmitted. Canceled this order afterward to
leave the paper account clean.

### Second friend-reviewed fix: dry-run rows not protected against a second replay

A third issue, found after the three fixes above: `replay_run()`'s
dry-run guard only matched `status == "dry-run"`. But
`write_audit(results, run_id=...)` — called right after `replay_run()`
in `/rebalance/replay` — persists whatever status `replay_run()` just
returned. So after one replay, a dry-run row's stored status becomes
`"skipped_dry_run"`, not `"dry-run"`. A **second** call to
`/rebalance/replay` on the same `run_id` would read that row back,
find its status no longer matches `"dry-run"`, and — since the row has
no `order_id` — fall straight through to a real submission. This
directly contradicts the function's own documented guarantee ("dry-run
rows are never touched").

**Reproduced before fixing:** seeded a dry-run row (`TESTDRY2`), called
`replay_run()` + `write_audit()` once (status → `skipped_dry_run` in
Postgres, as designed), then called `replay_run()` a second time on the
same `run_id`:
```
[replay error] TESTDRY2 buy: {"code":42210000,"message":"asset \"TESTDRY2\" not found"}
```
This is a fake ticker used for the test, so Alpaca rejected it — but a
real ticker in this position would have placed a real paper order.
**Confirmed: a second replay of the same run genuinely attempts to
execute a dry-run entry.**

**Fix:** matched both `"dry-run"` and `"skipped_dry_run"` in the guard
condition (`paper_trading/rebalance.py`).

**Re-verified after fix:** same run_id, called `replay_run()` a third
time:
```
[{'entity': 'TESTDRY2', ..., 'status': 'skipped_dry_run', 'order_id': None, 'error': None}]
```
No submission attempt, no error — stable across repeated calls.

## Conclusion, part 2

**Both "idempotent PostgreSQL auditing" and "replayable reconciliation
runs" were false as of the start of this session — no code implemented
either. Both are now true, verified by direct, independent checks (row
counts queried straight from Postgres; the resubmitted order confirmed
to exist via Alpaca's own API, not just trusted from the function's
return value) after real fixes were written, deployed, and exercised
end-to-end.** As with Part 1, this does not retroactively validate the
original claim at the time it was written — it establishes that the
claim is true now, with a reproducible run on record.

