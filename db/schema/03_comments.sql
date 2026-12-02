-- =====================================================================
-- Paper-Trading Portfolio Tracker  (CS 5200, Yumo Cheng)
-- Part 3: COMMENT ON for the 11 tables and the secondary indexes.
-- Why: pg_dump drops "--" comments but keeps COMMENT ON, so these are
-- the justifications that survive into db/dump/cheng_final_project.sql.
-- Idempotent (COMMENT ON just overwrites), so it lives in db/apply.sql:
-- reset.sql and `make apply-db` both run it.
-- =====================================================================

-- ---------------------------------------------------------------------
-- Tables (one line each)
-- ---------------------------------------------------------------------
COMMENT ON TABLE sector IS
    'Lookup: industry sector of a stock (Technology, Healthcare, ...).';
COMMENT ON TABLE exchange IS
    'Lookup: exchange a stock is listed on (NASDAQ, NYSE, ...).';
COMMENT ON TABLE investor IS
    'A user of the tracker; email is unique case-insensitively (uq_investor_email_lower).';
COMMENT ON TABLE stock IS
    'One row per ticker; the S&P 500 benchmark is ^GSPC with security_type INDEX and no sector/exchange.';
COMMENT ON TABLE daily_price IS
    'Weak entity of stock: one OHLC + volume row per (ticker, price_date), loaded from Yahoo Finance, insert-only.';
COMMENT ON TABLE portfolio IS
    'A paper-trading account of one investor; starting_cash is available from start_date; cash and holdings are derived (v_cash_balance, v_holdings).';
COMMENT ON TABLE cash_transaction IS
    'Deposit or withdrawal after the starting cash; insert-only (UPDATE/DELETE blocked by trigger).';
COMMENT ON TABLE trade IS
    'BUY/SELL of whole shares at a historical price; FK (ticker, trade_date) -> daily_price requires price data that day.';
COMMENT ON TABLE watchlist IS
    'A named list of tickers an investor watches; names unique per investor.';
COMMENT ON TABLE watchlist_item IS
    'M:N between watchlist and stock, with an optional target price.';
COMMENT ON TABLE trade_audit IS
    'Snapshot of a trade''s OLD row on UPDATE/DELETE (trigger); no FKs on purpose so history survives deletes.';

-- ---------------------------------------------------------------------
-- Secondary indexes (bonus): which queries use them, and why
-- ---------------------------------------------------------------------
COMMENT ON INDEX idx_trade_portfolio_date IS
    'Reads of ONE portfolio''s trades in date order: v_cash_balance, fn_portfolio_history '
    '(history replay by the trg_*_history_check triggers on every trade change), '
    'fn_position_history (v_holdings, fn_holding_pl), max(trade_date) in fn_event_date_order '
    'and the app''s default event date. Leading portfolio_id serves the filter, '
    '(trade_date, trade_id) the ORDER BY / max. Also serves ON DELETE CASCADE from portfolio '
    '(PostgreSQL does not index FK columns automatically).';

COMMENT ON INDEX idx_cash_portfolio_date IS
    'Same access pattern for cash: v_cash_balance, fn_portfolio_history (history replay), '
    'max(txn_date) in fn_event_date_order and the app''s default event date read ONE '
    'portfolio''s cash transactions in date order. Leading portfolio_id serves the filter, '
    '(txn_date, cash_txn_id) the ORDER BY / max; also serves ON DELETE CASCADE from portfolio.';

COMMENT ON INDEX uq_investor_email_lower IS
    'Enforces case-insensitive email uniqueness (Yumo@x.com = yumo@x.com) on every investor '
    'INSERT/UPDATE (app create/edit investor, seed); a plain UNIQUE(email) is case-sensitive. '
    'Would also serve WHERE LOWER(email) = LOWER(...) lookups.';
