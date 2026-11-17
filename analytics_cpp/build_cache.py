"""Build analytics_cpp/data/prices.npz from daily_price (READ-ONLY).

Run from the repo root, in the conda env spt-cpp:
    python -m analytics_cpp.build_cache [--out PATH]

Connection: env var SPT_DSN if set (any libpq conninfo string), otherwise the
DB_* keys of the repo-root .env (same keys as etl/db.py; spt-cpp has no
python-dotenv, so read_env_file parses it). The session is opened with
default_transaction_read_only=on, checked, and runs one SELECT.

Prices: split-adjusted, NOT dividend-adjusted (yfinance auto_adjust=False at
load time; daily_price has no adj_close). So adj_open = open, adj_close = close.
"""
import argparse
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import psycopg

from analytics_cpp import prices_cache

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
ENV_KEYS = {"DB_NAME": "dbname", "DB_USER": "user", "DB_PASSWORD": "password",
            "DB_HOST": "host", "DB_PORT": "port"}

QUERY = """\
SELECT d.ticker, d.price_date, d.open::float8, d.close::float8, s.security_type
FROM daily_price d JOIN stock s USING (ticker)
ORDER BY d.ticker, d.price_date"""


def read_env_file(path):
    """KEY=VALUE lines -> dict. Skips blanks and # comments.
    'single quoted' values (as setup/wizard.py writes them) lose the quotes and
    their \\\\ and \\' escapes; "double quoted" values just lose the quotes."""
    values = {}
    if not Path(path).exists():
        return values
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1].replace("\\'", "'").replace("\\\\", "\\")
        elif len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        values[key] = value
    return values


def connect_read_only():
    """Open a read-only session and prove it is read-only before returning."""
    read_only = "-c default_transaction_read_only=on"
    dsn = os.getenv("SPT_DSN")
    if dsn:
        conn = psycopg.connect(dsn, options=read_only)
    else:
        env = read_env_file(ENV_FILE)
        params = {kw: env.get(key, "") for key, kw in ENV_KEYS.items()}
        params["dbname"] = params["dbname"] or "portfolio_tracker"
        # Empty settings -> libpq defaults (socket, current user, peer auth)
        params = {kw: v for kw, v in params.items() if v}
        conn = psycopg.connect(**params, options=read_only)
    setting = conn.execute("SHOW default_transaction_read_only").fetchone()[0]
    if setting != "on":
        conn.close()
        raise RuntimeError(f"session is not read-only (default_transaction_read_only={setting})")
    return conn


def rows_to_arrays(rows):
    """(ticker, date, open, close, security_type) rows -> cache arrays.
    The date axis is the union of all dates; a missing (ticker, date) is NaN."""
    tickers = sorted({r[0] for r in rows})
    dates = sorted({r[1] for r in rows})
    t_index = {d: i for i, d in enumerate(dates)}
    n_index = {t: j for j, t in enumerate(tickers)}

    open_ = np.full((len(dates), len(tickers)), np.nan)
    close = np.full((len(dates), len(tickers)), np.nan)
    is_benchmark = np.zeros(len(tickers), dtype=bool)
    for ticker, day, o, c, security_type in rows:
        i, j = t_index[day], n_index[ticker]
        open_[i, j] = o
        close[i, j] = c
        is_benchmark[j] = security_type == "INDEX"
    return np.array(dates, dtype="datetime64[D]"), np.array(tickers), open_, close, is_benchmark


def missing_report(tickers, open_, close, is_benchmark):
    """One text line per ticker: missing open / close counts + benchmark flag."""
    lines = [f"{'ticker':<8}{'missing open':>14}{'missing close':>15}  benchmark"]
    for j, ticker in enumerate(tickers):
        lines.append(f"{ticker:<8}{int(np.isnan(open_[:, j]).sum()):>14}"
                     f"{int(np.isnan(close[:, j]).sum()):>15}  {'yes' if is_benchmark[j] else ''}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the price cache (read-only DB access).")
    parser.add_argument("--out", default=str(prices_cache.DEFAULT_PATH))
    args = parser.parse_args(argv)

    with connect_read_only() as conn:
        db_name = conn.info.dbname
        rows = conn.execute(QUERY).fetchall()
    if not rows:
        raise SystemExit("daily_price is empty: nothing to cache")

    dates, tickers, open_, close, is_benchmark = rows_to_arrays(rows)
    meta = {
        "source_query": QUERY,
        "database": db_name,
        "first_date": str(dates[0]),
        "last_date": str(dates[-1]),
        "row_count": len(rows),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "price_basis": "split-adjusted, not dividend-adjusted; adj_open = open, adj_close = close",
        "benchmarks": [str(t) for t, b in zip(tickers, is_benchmark) if b],
    }
    prices_cache.save(args.out, dates, tickers, open_, close, is_benchmark, meta)

    print(missing_report(tickers, open_, close, is_benchmark))
    print(f"\nT={len(dates)} days ({dates[0]} .. {dates[-1]}), N={len(tickers)} tickers, "
          f"{len(rows)} rows from database '{db_name}'")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
