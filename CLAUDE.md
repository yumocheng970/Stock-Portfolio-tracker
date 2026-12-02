# CS 5200 Project: Paper-Trading Portfolio Tracker

## How to work with me
- I must understand and be able to explain all code (course requires my own work).
- Work in small steps. One table / function / feature at a time.
- Before writing code, explain the plan in English and Chinese. After writing, explain what each part does.
- Do not generate the whole project at once. Stop after each step and wait for me.
- I'm learning Python: explain Python syntax clearly.
- Be direct; point out design problems.
- Ask before running anything with sudo, DROP DATABASE, or deleting files.

## How to report
When you finish a step, reply in this order, and keep it short:
1. STATUS (max 3 lines): what's done, test count, and the commit hash + commit message.
2. NEEDS MY DECISION: only questions I must answer. Write "None" if there are none.
3. NEXT: one line.
Put the full explanation (how the code works, EN + 中文, with a tiny example) in a file
docs/notes/<step-name>.md instead of the chat, and tell me the file name.
Whenever a step makes a design decision or finds a limitation, add a line to
docs/notes/report_material.md (final report material, Task 5) as part of that step.

Commit rules:
- Commit at the end of every step, after all tests pass. Never commit failing tests.
- Message format: one short summary line (what changed and why),
  e.g. "Add v_cash_balance view and tests (fan-out safe)"
- No Co-Authored-By (or any other trailer) line: the message is only the summary line. Don't ask again.

## How to plan
Every plan must START with this short summary (max 10 lines), before any details:
1. APPROACH: 2-3 lines, plain words.
2. FILES: which files will be created or changed.
3. EXISTING TESTS CHANGED: list each one and why, or "None".
4. DECISIONS FOR ME: or "None".
5. RISKS: anything that could break, or "None".
Then the details.

## Environment
- WSL (Ubuntu) on Windows 11; Linux user `ethan`; project conda env is `spt` (`conda activate spt`;
  Python 3.12, psycopg 3, pandas, python-dotenv, yfinance, pytest). Not `base`.
- Repo: ~/projects/5200/Stock-Portfolio-tracker (app/, db/, etl/, data/, docs/, tests/)
- analytics_cpp/ is an OPTIONAL EXTENSION from the proposal (not out of scope). Build it only after
  the Python CLI app works; if it isn't built, it goes in the final report's "Future work" section
- PostgreSQL 16 in WSL, role `ethan`. Two databases:
  - `portfolio_tracker`: REAL data (loaded prices). Never run tests here.
  - `portfolio_tracker_test`: tests only, rebuilt from scratch by every `make test`.
- Tests: `make test` = rebuild portfolio_tracker_test with reset.sql + SQL tests + pytest.
  db/tests/test_schema.sql exits non-zero if any test fails.
- Always rebuild with reset.sql (drops ALL data): `psql <db> -f db/reset.sql`. On portfolio_tracker
  that wipes the loaded prices: re-run `make load-prices` afterwards.
- New views/functions/triggers/analysis reach the REAL DB with `make apply-db` (db/apply.sql),
  never reset.sql. New idempotent object files go in db/apply.sql (reset.sql includes it).
  Never run schema files one at a time: 01 alone silently drops Part 2's FKs.
  New TABLE files go in db/reset.sql; every other new file goes in db/apply.sql.
- Python connects via etl/db.py using .env (git-ignored; template .env.example). Default is the
  Unix socket DB_HOST=/var/run/postgresql with peer auth (conda's libpq looks in /tmp otherwise).
- Run ETL as modules from the repo root: `python -m etl.load_prices` (or `make load-prices`),
  `python -m etl.seed_sample_data [--replace]` (or `make seed` / `make reseed`)
- Never write the DB password in code or commit it; read it from a git-ignored .env file
- DBeaver (Windows) connects via localhost:5432
- Final deliverable: `db/dump/cheng_final_project.sql` (pg_dump --no-owner --no-privileges
  --column-inserts --rows-per-insert=1000, \restrict lines stripped: runs in psql AND DBeaver; plain SQL:
  DDL, data, functions, procedures, triggers, views, indexes). Regenerate right before submission:
  `make dump && make verify-dump` (db/tests/verify_dump.sh restores it into a temporary DB with psql
  and again WITHOUT psql via db/tests/restore_without_psql.py, compares both, drops the temp DB)

## Stack
PostgreSQL, Python 3 + psycopg (CLI numbered menus), tabulate (terminal tables), matplotlib-base
(Agg backend, PNG charts), yfinance (auto_adjust=False, insert-only refresh), Faker for names/emails

## Schema (11 tables)
investor, portfolio, cash_transaction, trade, stock, sector, exchange,
daily_price (PK ticker+price_date), watchlist, watchlist_item (M:N), trade_audit.
S&P 500 = stock row '^GSPC', security_type INDEX, no sector/exchange.
^GSPC may be on watchlists (watching is fine); only trading an INDEX is blocked.
Done so far:
- db/schema/01_reference_tables.sql (sector, exchange, investor, stock, daily_price)
- db/schema/02_portfolio_tables.sql (portfolio, cash_transaction, trade, watchlist, watchlist_item, trade_audit)
- db/reset.sql: rebuilds everything in order (one transaction)
- db/programmability/01_trade_validation.sql: trg_trade_validate (BEFORE INSERT OR UPDATE on trade):
  price in day's low..high, no INDEX, UPDATE only shares/price (ticker change allowed only via stock rename cascade)
- db/programmability/02_cash_txn_immutable.sql (written by me): trg_cash_txn_immutable
  (BEFORE UPDATE OR DELETE, row-level: rejects UPDATE and direct DELETE; allows cascade delete
  when parent portfolio is already gone) and trg_cash_txn_no_truncate (BEFORE TRUNCATE,
  statement-level; also blocks TRUNCATE portfolio/investor CASCADE, so cleanup must use DELETE)
- db/programmability/03_trade_audit.sql (written by me): trg_trade_audit is AFTER (not BEFORE)
  UPDATE OR DELETE, row-level: copies OLD row into trade_audit, so only changes that actually
  happen are logged (rejected/cancelled ones never reach it). Cascade deletes and ticker renames
  are audited too. trg_trade_no_truncate (BEFORE TRUNCATE) because TRUNCATE skips row triggers.
- db/views/01_v_cash_balance.sql: v_cash_balance, one row per portfolio: starting_cash, deposits,
  withdrawals, buys, sells, cash_balance. Each child table pre-aggregated per portfolio (CTE),
  then LEFT JOINed (no fan-out); COALESCE turns missing parts into 0. Shows CURRENT balance
  (all rows, any date). WHERE portfolio_id = X is pushed into both CTEs and uses
  idx_trade_portfolio_date / idx_cash_portfolio_date.
  Views load in reset.sql BEFORE programmability. Trigger 2d does NOT use it (needs running history);
  tests use it as a cross-check against fn_portfolio_history; execute_trade() and the app will use it
- db/programmability/04_balance_checks.sql: trigger 2d.
  fn_portfolio_history(id): running cash_after / shares_after per event (window SUM, ROWS UNBOUNDED
  PRECEDING; order date, cash before trades, id). fn_check_portfolio_history(id): raises at first
  negative point (trg_cash_never_negative / trg_shares_never_negative, DETAIL has date + amount).
  trg_trade_date_order / trg_cash_txn_date_order (BEFORE INSERT, shared fn_event_date_order):
  lock portfolio, trg_date_before_start / trg_date_before_latest / trg_cash_txn_future_date.
  trg_trade_history_check (AFTER INSERT/UPDATE/DELETE) / trg_cash_txn_history_check (AFTER INSERT):
  lock portfolio, replay whole history; portfolio gone = cascade delete -> skip.
- db/views/02_v_holdings.sql: fn_position_history(id) walks each ticker's trades in order
  (date, trade_id) with a recursive CTE, carrying shares / avg cost (full precision) / realized P/L.
  v_holdings = portfolio CROSS JOIN LATERAL fn_position_history, last row per (portfolio, ticker):
  shares_held, avg_cost, cost_basis, realized_pl, is_open, trade_count, last_trade_date.
  Closed positions kept (is_open false, avg_cost NULL, cost_basis 0). No unrealized P/L (needs a
  price date; later = shares_held * close - cost_basis)
- db/programmability/05_execute_trade.sql: PROCEDURE execute_trade(portfolio_id, ticker, trade_type,
  shares, trade_date, price DEFAULT NULL, INOUT trade_id). Normalizes (trim + upper), adds only
  exec_missing_input / exec_no_price_data, NULL price = that day's close, then one INSERT; all
  trigger/CHECK/FK errors pass through. No COMMIT, no own lock. CALL args can't contain subqueries.
- db/tests/test_schema.sql: constraint/cascade/trigger/view/procedure tests (runs in a rolled-back transaction)
- ETL A (real prices): data/tickers.csv (25 stocks, 8 sectors, + ^GSPC; kept by hand),
  etl/load_prices.py (yfinance auto_adjust=False, 2021-01-01 .. YESTERDAY, rounded half-up to 2 dp,
  insert-only: downloads dates after the last stored one + ON CONFLICT DO NOTHING; rows breaking a
  CHECK are skipped and logged; one transaction per ticker), tests/test_clean_prices.py (pytest),
  db/tests/check_prices.sql (read-only checks on the real DB, `make check-prices`), Makefile
- db/programmability/06_record_cash_transaction.sql: PROCEDURE record_cash_transaction(portfolio_id,
  txn_type, amount, txn_date, INOUT cash_txn_id), same style as execute_trade (exec_missing_input).
- db/programmability/07_restore_trade.sql: PROCEDURE restore_trade(audit_id, INOUT trade_id): re-inserts
  a deleted trade from its trade_audit DELETE row with its ORIGINAL trade_id (OVERRIDING SYSTEM VALUE),
  errors exec_audit_not_found / exec_restore_not_delete / exec_trade_already_restored /
  exec_restore_not_latest. DECIDED: "exact-replay exemption": fn_event_date_order skips ONLY
  trg_date_before_latest when NEW equals the trade's LATEST audit row and that row is a DELETE
  (data-defined, no session flag). Start date, trg_trade_validate, FK and history replay still run.
  A restore adds no audit row.
- db/programmability/08_stock_protection.sql: trg_stock_benchmark_protected (BEFORE UPDATE OR DELETE on
  stock): ^GSPC can't be deleted or have its ticker changed (fn_monthly_returns looks it up by name);
  company name edits allowed. DECIDED by user (App 6).
- ETL B (sample users): etl/simulate.py (pure; walks each portfolio forward: BUY only what cash allows,
  SELL only what is held, cash before trades same day), etl/seed_sample_data.py (seed 5200, Faker
  40.40.0, SIM_END 2026-10-30; 15 investors, 1-3 portfolios, 20-60 trades via CALL execute_trade with
  NULL price, cash via CALL record_cash_transaction, watchlists, audit demo on each portfolio's LAST
  trade; ONE transaction: any DB rejection rolls back everything). tests/test_simulate.py,
  db/tests/check_sample_data.sql (read-only + fingerprint). `make seed` refuses if investors exist;
  `make reseed` (--replace) deletes all investors, clears trade_audit and RESTARTs identity ids
  (DECIDED: so reruns are identical, ids included)
- db/apply.sql: idempotent objects only (views, programmability, analysis, indexes), included by
  reset.sql; `make apply-db` applies it to portfolio_tracker in one transaction, data untouched.
- db/analysis/: 00_indexes.sql (idx_daily_price_date DROPPED: added, measured, unused per EXPLAIN),
  fn_monthly_returns(portfolio, from_month, to_month) [Q1, Modified Dietz (flows weighted from the
  start of their day), vs ^GSPC (first-month base = close before start_date, else open), LAG for
  start values, filter after LAG, cumulative = EXP(SUM(LN(1+r))) OVER, last month partial to today],
  fn_sector_allocation(portfolio, as_of, include_cash) [Q2, cash row by default],
  fn_top_movers(start, end, limit) [Q3, RANK, ties kept, gainers > 0 / losers < 0],
  fn_holding_pl(portfolio, as_of) [Q4, trades up to as_of via fn_position_history],
  fn_watchlist_targets_reached(investor, as_of) [Q5]. NULL date = today (CURRENT_DATE, DECIDED:
  agrees with v_cash_balance); closes = latest close <= that date (per ticker, uses the PK).
- Python CLI app (Task 4), design in docs/app_design.md (CRUD matrix, menu tree, roadmap).
  Run: `python -m app` (demos; exit with 0) or `make run` / `make run-test-db` (Ctrl+C under make
  prints "make: *** Interrupt"; DB_NAME env overrides .env). Layers under app/:
  data_access.py = ALL SQL (each function in `with conn.transaction():`, dict rows, NotFoundError);
  errors.py = MESSAGES for EVERY constraint/index/trg_/exec_ name (catalog test enforces it) +
  SQLSTATE fallbacks, safe_call() -> (ok, result) prints friendly message; inputs.py (re-ask,
  confirm_typed); menu.py run_menu(title, [(label, fn)], session) (fn may return "back");
  display.py print_table (tabulate); session.py Session dataclass; menus/ = NO SQL (test greps it).
  Rules stay in the DB; the app checks only input shape. Deletes: typed confirmation (email/name).
  Python bugs still show a traceback until the final step. tests/conftest.py `conn` fixture: test DB
  only, force_rollback transaction (data_access transactions become savepoints).
  App 2 (DONE): menus/portfolio_menu.py: list (cash, market value, total), create, choose -> home:
  summary (v_cash_balance + fn_holding_pl open holdings), buy/sell (CALL execute_trade, Enter price =
  close), deposit/withdraw (CALL record_cash_transaction), rename, delete (typed portfolio name).
  Hints (cash, shares held, latest allowed date, day's low/high/close) are SHOWN, never enforced.
  DECIDED: every date prompt's Enter = GREATEST(latest price date, portfolio's latest allowed
  date) (da.default_event_date), with "prices: first to last" shown; NOT today (would block trading).
  App 3 (DONE): menus/trade_history_menu.py (Portfolio home item 4): list (date, trade_id; ticker
  filter), edit shares/price, delete (type the trade id), audit log (newest first, status
  restorable/restored), restore (CALL restore_trade). errors.format_money_in_text adds 1,234.56
  separators to DB DETAIL amounts. Makefile psql runs with -P pager=off.
  App 4 (DONE): menus/watchlist_menu.py (Investor home item 2): list (items, targets reached),
  create, choose -> home: list items (close, target, % vs target, reached), add (ask_ticker
  allow_index=True: ^GSPC may be watched), edit target (Enter keep, 'none' -> inputs.CLEAR sentinel ->
  NULL), remove, rename, delete (type the name). "Reached" always from fn_watchlist_targets_reached.
  App 5 (DONE): menus/reports_menu.py (Portfolio home item 5): monthly return vs S&P (from/to months;
  DECIDED: to-month Enter = month of the latest price date, not the current month), sector allocation
  (as-of, cash incl., shares unsigned), P/L per holding (open/closed + totals); menus/market_menu.py
  (Main 2): top movers (end = latest price date, start = end - 30 days; end < start checked in the app).
  da wrappers return exactly the fn_ output. menus/common.py: show_price_range, ask_event_date,
  ask_ticker (shared prompts). display: format_pct (+12.34 %), round2 = half UP like PostgreSQL.
  Roadmap: App 1 foundation+investor (DONE) | App 2 portfolio (DONE) | App 3 (DONE) | App 4 (DONE) |
  App 5 (DONE) | App 6 (DONE) |
  App 3 trade history/audit/restore | App 4 watchlists | App 5 reports (queries 1-5) |
  App 6 market data/admin | extras: PNG charts, CSV trade import (all-or-nothing), rebalance |
  final step before submission: friendly "unexpected error" message + log file instead of tracebacks.
  App 2 polish: dates accept YYYY-M-D (inputs.parse_date); Enter with no default says why;
  ask_ticker re-asks unknown tickers and INDEX (Enter = cancel); exec_no_price_data /
  exec_missing_input show only the DB DETAIL (errors.DETAIL_REPLACES_MESSAGE); `make run-readonly`
  (PGOPTIONS default_transaction_read_only=on, start screen says READ-ONLY, 25006 friendly).
- RULE (learned 2026-11-07): scripted / piped app runs on the REAL DB only with `make run-readonly`
  (or PGOPTIONS='-c default_transaction_read_only=on'). A desynced script once created a portfolio
  there (removed; fingerprint restored; the user reseeded the real DB later that day).
  App 6 (DONE): market_menu: top movers, list stocks (sector filter), price history (Enter = last 30
  price days). menus/admin_menu.py (Main 3): add stock (app/market_data.fetch_history downloads +
  cleans with the loader code, raises DownloadError; THEN da.add_stock_with_prices = ONE transaction
  incl. a new sector/exchange typed at the prompt), edit, rename ticker (stock_usage counts, ON UPDATE
  CASCADE, audit rows keep old ticker), delete (RESTRICT decides), refresh all prices
  (da.refresh_all_prices -> etl.load_prices.refresh_tickers over ALL stock rows, download injectable),
  list sectors/exchanges. DECIDED: app never writes data/tickers.csv. Tests: unittest.mock for every
  download + autouse conftest.no_network (yfinance.Ticker raises). NEVER add/refresh on the real DB.
  Extra 1 (DONE): app/charts.py (matplotlib Agg; save_returns_chart / save_sector_chart /
  save_movers_chart(rows, ..., out_dir=None) -> (png, csv) or None; CSV = the SQL rows unchanged;
  CHART_DIR = charts/ (git-ignored) looked up at call time; is_wsl / open_in_windows via wslpath +
  explorer.exe). menus/common.offer_chart("save_..._chart", *args) after monthly / sector reports and
  top movers (y/N; lazy import so matplotlib loads only on demand). print_table(thousands=("volume",)).
  Extra 2 (DONE): Portfolio home 8 "Import from CSV". app/csv_import.py (pure: to_linux_path converts
  C:\... -> /mnt/c/..., read_events checks the SHAPE of ALL rows -> (events, errors), utf-8-sig, max
  1000 rows (measured 1.7 s), history_order = date, cash before trades, row; preview). da.import_events
  = ONE transaction, each row via execute_trade / record_cash_transaction; first refusal ->
  ImportRowError(row, error) -> "Row N: <message + DETAIL>", everything rolled back. Read-only ->
  refused up front. Samples: data/samples/import_valid.csv, import_fails_row_6.csv (+ README).
  Portfolio home is now: 1 Summary 2 Buy 3 Sell 4 Trade history 5 Reports 6 Deposit 7 Withdraw
  8 Import from CSV 9 Rename 10 Delete.
  Extra 3 (DONE): Portfolio home 9 "Rebalance" (Rename 10, Delete 11). app/rebalance.py (pure):
  parse_targets("AAPL 30, KO=10") -> (targets, errors); plan_rebalance(cash, holdings, prices, targets)
  -> Plan: SELL n = ceil, BUY n = floor (proof: cash_after >= V(1 - targets) - kept >= 0), held
  tickers not in targets KEPT (0 sells all), no minimum-trade threshold, trades SELLs first.
  da.latest_closes (latest close <= date), da.execute_rebalance = ONE transaction, refusal ->
  RebalanceTradeError("BUY 60 BBB", error). Read-only: preview allowed, refused at confirm.
  Final step (DONE): app/error_log.py: setup_logging (RotatingFileHandler logs/app.log, 1 MB x 3
  backups, LOG_DIR looked up at call time), report_unexpected(error, action, conn) -> logs with
  secrets.token_hex(3) id + exc_info traceback, recover_connection (rollback if not IDLE), APP_DEBUG=1
  prints the traceback; run_menu catches Exception (re-raises KeyboardInterrupt / EOFError) and shows
  the menu again. __main__: exit 2 can't connect / 3 database missing (server text; no SQLSTATE) / 4
  schema missing (da.missing_schema_objects) / 1 unexpected outside menus; sys.exit(main()).
  Tests: conftest.log_to_tmp_path (autouse, tmp_path_factory) so logs never go into the repo.
- Submission check (DONE 2026-11-07): dump regenerated + verified; README rewritten as full build
  instructions (prerequisites + download pages, clone, env, .env table per platform, restore with
  db/dump/ path, run, errors, developers); fresh-machine test passed on a clean clone (WSL Ubuntu
  24.04; Windows native / macOS written but untested). environment.yml is now PORTABLE (no build
  strings; only the 8 imported libraries; Faker=40.40.0 exact; C++ / kaggle deps dropped);
  requirements.txt the same for pip. `make package` -> cheng_project.zip (git archive of HEAD minus
  analytics_cpp/, CLAUDE.md and docs/ except docs/app_design.md (DECIDED: excluded; file list =
  git ls-tree HEAD | grep -v ... + docs/app_design.md); git-ignored; warns on uncommitted changes).
- Windows test fixes (2026-11-08; user's Windows: PostgreSQL 18.6, native, Miniforge Prompt): setup wizard
  setup.sh / setup.bat (call conda; --no-capture-output) -> python -m setup (setup/wizard.py: per-platform
  defaults, getpass, test connection + re-ask, "Connected to PostgreSQL X on host:port as user.", version
  >= 16 gate, .env single-quoted values, CREATE DATABASE via sql.Identifier, never restore into tables,
  ask before overwriting .env). db/restore.py (restore_dump + RESET search_path; python -m db.restore;
  db/tests/restore_without_psql.py is a wrapper). app/trading_days.py + da.trading_day_info +
  common.ask_trading_date (Buy/Sell per ticker, Rebalance via ^GSPC; re-ask with reason + nearest days).
  charts.can_open_charts / open_chart (WSL explorer.exe, Windows os.startfile, macOS open).
  setup.bat TESTED by the user on Windows 11 (PostgreSQL 18.6): end to end, restore 0.6 s, 1,155 trades.
  Follow-up fixes: ask_trading_date respects the portfolio's earliest allowed date (da.trade_context
  latest_allowed): too early -> re-ask with the first trading day on/after it; suggestions never before
  it. app.__main__.service_hint: a timeout on localhost -> "Nothing answered on host:port. Is the
  PostgreSQL service running? (Windows: Win+R -> services.msc ...)" (app startup + wizard); the app
  sets PGCONNECT_TIMEOUT=10 by default.
- Ticker help (2026-11-08): every ticker prompt "(? = list)": common.show_ticker_list(kind) with
  da.ticker_catalog(kind: stocks / all / held, portfolio) + app/ticker_help.format_catalog (by sector,
  two per line); common.match_company (da.search_company, ILIKE, escaped): 1 match -> confirm,
  several -> list. ask_ticker(session, allow_index, held_only): Sell = held_only. Rebalance targets:
  "?" + resolve_target_names; admin ask_existing_stock: "?" (all) + names. Hints only.
- Trade confirm (2026-11-09): Buy/Sell show a preview (app/trade_preview.py, pure: preview_text,
  concentration_after_buy, concentration_warning) + "Confirm? (y/N)" (Enter = No -> "Cancelled, nothing
  saved"). Buy only: warning if one ticker > CONCENTRATION_WARNING_PCT (40) of holdings + cash at the trade
  day's closes (da.open_holdings + da.latest_closes); never blocks. Menu tests that buy/sell need a "y".
  Cash after < 0 -> "Not enough cash ... (you have X)" replaces the warning, "Confirm anyway?".
  da.trade_context also returns the latest event (replay order) -> show_context prints
  "New events must be dated on or after D (the latest event: ... / the portfolio's start date)".
  Deposit/Withdraw: preview (trade_preview.cash_preview_text + CASH_FINAL_NOTE) + "Confirm? (y/N)".
- COMMENT ON (2026-12-02): db/schema/03_comments.sql (in db/apply.sql; idempotent): COMMENT ON TABLE x11
  + COMMENT ON INDEX idx_trade_portfolio_date / idx_cash_portfolio_date / uq_investor_email_lower
  (pg_dump drops -- comments, keeps COMMENT ON). 2 SQL tests check they exist.
Next: final report (docs/notes/report_material.md) + video; right before upload: make dump &&
make verify-dump, commit, make package
- Trigger errors: ERRCODE check_violation + USING CONSTRAINT = 'trg_...' so Python maps them
  the same way as chk_/fk_/uq_ names (e.diag.constraint_name)

## Before submission (routine)
1. `make dump && make verify-dump` (must end with ALL OK), then commit the dump.
2. Update EVERY number in README.md that depends on the dump or the data, and list what changed:
   dump size (MB), statement and INSERT counts (DBeaver step), restore time, row counts (e.g.
   1,155 trades, 15 investors, 26 stocks, price rows), object counts (tables / views / functions /
   procedures / triggers), the price date range in the first paragraph, and the test counts.
   (Find them with grep; compare with the restored DB / `make test` output.)
3. `make test`, commit, `make package` (commit first: the zip has committed files only), push.

## Design decisions
- Holdings and cash derived via views (v_holdings, v_cash_balance), never stored
- Cash = starting cash + deposits - withdrawals - buys + sells
- portfolio has start_date (simulation start) separate from created_date; all trades/cash txns >= start_date
- New trade/cash txn date >= portfolio's latest trade/cash txn date (>=, not >)
- Same-day ordering: cash transactions before trades (DECIDED, keep). Consequence: a withdrawal
  entered after a same-day SELL can't use that SELL's proceeds (it is replayed before the SELL)
- Buy fails if not enough cash; sell fails if not enough shares; withdrawal fails if > cash
- Trade price within that day's low/high; trade date must have price data
- Row-level rules (price range, not INDEX, valid date) in BEFORE INSERT OR UPDATE trigger, not only in execute_trade()
- Portfolio row lock (SELECT ... FOR UPDATE) is taken by the 2d triggers, so direct SQL is safe too;
  execute_trade() does not lock; the triggers do. Relies on READ COMMITTED (default isolation level)
- Trade update/delete: replay history, reject if cash or shares ever < 0
- Trade updates: only shares and price can change
- Cash transactions cannot be updated or deleted
- trade_audit: no FKs; columns include operation, changed_at, changed_by.
  Intentional snapshot table (copies old trade columns), so not strict 3NF; justify in report
  (history must survive deletion of the trade/portfolio, and must show values as they were)
- Money NUMERIC(14,2); prices NUMERIC(12,2) rounded on load
- Starting cash > 0 and <= 10,000,000; per-transaction deposit cap (CHECK)
- Email unique case-insensitive: unique index on LOWER(email)
- Portfolio and watchlist names unique per investor
- FK actions: investor -> portfolio/watchlist CASCADE; portfolio -> trade/cash_transaction CASCADE;
  watchlist -> watchlist_item CASCADE; stock -> daily_price/watchlist_item CASCADE;
  FKs to stock.ticker use ON UPDATE CASCADE
- trade has NO direct FK to stock. Instead FK (ticker, trade_date) -> daily_price (ticker, price_date)
  ON DELETE RESTRICT ON UPDATE CASCADE: guarantees stock exists AND has a price that day.
  Deleting a stock with trades is blocked (its daily_price cascade hits this RESTRICT);
  ticker renames flow stock -> daily_price -> trade
- Name constraints (chk_..., fk_..., uq_...) so Python can map errors to friendly messages
- Simplifications: no login, no dividends/fees, whole shares, splits not handled
- P/L uses average cost; returns exclude deposits/withdrawals
- Secondary indexes justified in SQL comments (bonus)
## db/ layout
- db/schema/: CREATE TABLE files, numbered in run order (01_, 02_, ...)
- db/views/: views (v_holdings, v_cash_balance, ...)
- db/programmability/: functions, procedures, triggers
- db/dump/: final pg_dump, cheng_final_project.sql
