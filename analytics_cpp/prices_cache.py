"""Save / load the price cache (analytics_cpp/data/prices.npz).

Layout (T = trading days, N = tickers):
    dates         datetime64[D]  [T]    sorted ascending
    tickers       str            [N]    sorted
    open, close   float64        [T, N] NaN = no row for that ticker on that date
    is_benchmark  bool           [N]    True for security_type INDEX (^GSPC)
    meta          dict                  stored as one JSON string (key "meta_json")

np.load(allow_pickle=False): the file holds plain arrays only, so loading
it can never run code.
"""
import json
from pathlib import Path

import numpy as np

DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "prices.npz"


def save(path, dates, tickers, open_, close, is_benchmark, meta):
    """Write the cache. Checks shapes first so a broken cache is never written."""
    dates = np.asarray(dates, dtype="datetime64[D]")
    tickers = np.asarray(tickers, dtype=str)
    open_ = np.asarray(open_, dtype=np.float64)
    close = np.asarray(close, dtype=np.float64)
    is_benchmark = np.asarray(is_benchmark, dtype=bool)

    T, N = len(dates), len(tickers)
    if open_.shape != (T, N) or close.shape != (T, N):
        raise ValueError(f"open/close must be shape ({T}, {N}), got {open_.shape} / {close.shape}")
    if is_benchmark.shape != (N,):
        raise ValueError(f"is_benchmark must be shape ({N},), got {is_benchmark.shape}")

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        path,
        dates=dates,
        tickers=tickers,
        open=open_,
        close=close,
        is_benchmark=is_benchmark,
        meta_json=np.array(json.dumps(meta, sort_keys=True)),
    )


def load(path=DEFAULT_PATH):
    """Read the cache back as a dict of arrays + 'meta' (a dict)."""
    with np.load(path, allow_pickle=False) as npz:
        return {
            "dates": npz["dates"],
            "tickers": npz["tickers"],
            "open": npz["open"],
            "close": npz["close"],
            "is_benchmark": npz["is_benchmark"],
            "meta": json.loads(str(npz["meta_json"])),
        }
