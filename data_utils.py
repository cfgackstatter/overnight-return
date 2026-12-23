"""Data fetching, ticker persistence, and strategy computation."""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import numpy as np
import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
TICKERS_FILE = ROOT / "tickers.txt"
EXAMPLE_TICKERS_FILE = ROOT / "tickers.example.txt"
DEFAULT_TICKERS = ["SPY", "QQQ", "DIA", "IWM"]
START = "1990-01-01"
TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,14}$")
# Schwab standard rate for debit balances $100–$24,999.99 (base 10.50% + 1.825%, as of 2026-12-11)
DEFAULT_MARGIN_RATE = 12.325
MARGIN_DAYCOUNT = 360
DEFAULT_COST_BPS = 1.0  # spread/slippage per side; Schwab/IB US ETF commissions are $0
DEFAULT_BORROW_RATE = 0.30  # annual stock-loan fee, liquid ETFs
OPT_STEP = 0.1
OPT_LEVS = tuple(round(-2.0 + i * OPT_STEP, 1) for i in range(41))
MIN_OPT_OBS = 20
MIN_OPT_ANN_VOL = 0.05  # ignore cash-like books whose Sharpe is dominated by tiny volatility
CASH_PRIMARY = "SGOV"
CASH_FALLBACK = "BIL"
CASH_ASSET = "CASH"
VIX_SYMBOL = "^VIX"

cache_lock = Lock()


def _parse_tickers(path: Path) -> list[str]:
    return [
        line.strip().upper()
        for line in path.read_text().splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def load_tickers() -> list[str]:
    for path in (TICKERS_FILE, EXAMPLE_TICKERS_FILE):
        if path.exists():
            tickers = list(dict.fromkeys(_parse_tickers(path)))
            if tickers:
                return tickers
    return DEFAULT_TICKERS.copy()


def save_tickers(tickers: list[str]) -> None:
    TICKERS_FILE.write_text("\n".join(dict.fromkeys(tickers)) + "\n")


def normalize_ticker(raw: str | None) -> str | None:
    symbol = (raw or "").strip().upper()
    return symbol if TICKER_RE.fullmatch(symbol) else None


def resolve_name(symbol: str) -> str:
    """Fetch instrument name from Yahoo Finance; fall back to the symbol."""
    try:
        info = yf.Ticker(symbol).info or {}
        return info.get("longName") or info.get("shortName") or symbol
    except Exception:
        return symbol


def load_names(tickers: list[str]) -> dict[str, str]:
    if not tickers:
        return {}
    workers = min(8, len(tickers))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        names = list(pool.map(resolve_name, tickers))
    return dict(zip(tickers, names, strict=True))


def dropdown_options(
    tickers: list[str],
    names: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    names = names or {}
    options = []
    for symbol in tickers:
        name = names.get(symbol)
        label = f"{symbol} — {name}" if name and name != symbol else symbol
        options.append({"label": label, "value": symbol})
    return options


def session_dropdown_options(
    tickers: list[str],
    names: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    return [{"label": "Cash — SGOV/BIL", "value": CASH_ASSET}, *dropdown_options(tickers, names)]


def _flatten(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(0)
    return df


def _extract_symbol(raw: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Pull one symbol's OHLCV from a yfinance download frame."""
    if isinstance(raw.columns, pd.MultiIndex):
        level0 = raw.columns.get_level_values(0)
        if symbol in level0:
            return raw[symbol].copy()
        if "Open" in level0 or "Close" in level0:
            return _flatten(raw)
    return raw.copy()


def _to_ohlc(df: pd.DataFrame) -> pd.DataFrame | None:
    df = _flatten(df).reset_index()
    if "Date" not in df.columns and "Datetime" in df.columns:
        df = df.rename(columns={"Datetime": "Date"})
    if not {"Date", "Open", "Close"}.issubset(df.columns):
        return None
    out = df[["Date", "Open", "Close"]].dropna()
    out["Date"] = pd.to_datetime(out["Date"]).dt.tz_localize(None)
    return out.sort_values("Date").reset_index(drop=True)


def calculate_daily_strategies(df: pd.DataFrame) -> pd.DataFrame:
    """Overnight / intraday / buy-hold returns and cumulative indices."""
    df = df.sort_values("Date").reset_index(drop=True)
    overnight = df["Open"] / df["Close"].shift(1) - 1
    intraday = df["Close"] / df["Open"] - 1
    buy_hold = df["Close"].pct_change()

    out = pd.DataFrame(
        {
            "Date": df["Date"],
            "overnight_return": overnight,
            "intraday_return": intraday,
            "buy_hold_return": buy_hold,
        }
    ).dropna()

    return _with_indices(out)


def _with_indices(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy().reset_index(drop=True)
    out["overnight_index"] = (1 + out["overnight_return"]).cumprod()
    out["intraday_index"] = (1 + out["intraday_return"]).cumprod()
    out["buy_hold_index"] = (1 + out["buy_hold_return"]).cumprod()
    return out


def apply_leverage(
    df: pd.DataFrame,
    leverage: float = 1.0,
    margin_rate: float = DEFAULT_MARGIN_RATE,
) -> pd.DataFrame:
    return apply_assumptions(df, leverage=leverage, margin_rate=margin_rate)


def _align_on_dates(frames: list[pd.DataFrame]) -> pd.DataFrame:
    dates = frames[0][["Date"]]
    for frame in frames[1:]:
        dates = dates.merge(frame[["Date"]], on="Date", how="inner")
    return dates.sort_values("Date").reset_index(drop=True)


def _session_pnl(
    asset: pd.Series,
    cash: pd.Series,
    leverage: float,
    cal_days: pd.Series,
    *,
    overnight: bool,
    margin_rate: float,
    borrow_rate: float,
    cost_bps: float,
    skip: pd.Series | None = None,
) -> pd.Series:
    lev = float(leverage or 0.0)
    mag = abs(lev)
    skip = skip if skip is not None else pd.Series(False, index=asset.index)
    held = (~skip) & (mag > 0)
    finance = (max(mag - 1.0, 0.0) * (margin_rate / 100) * cal_days / MARGIN_DAYCOUNT) if overnight else 0.0
    borrow = (mag * (borrow_rate / 100) * (cal_days if overnight else 1) / MARGIN_DAYCOUNT) if lev < 0 else 0.0
    cost = 2 * (cost_bps / 10_000) * mag
    pnl = lev * asset - finance - borrow - cost
    return pnl.where(held, cash)


def build_book(
    night_df: pd.DataFrame,
    day_df: pd.DataFrame,
    cash: pd.DataFrame | None = None,
    vix: pd.DataFrame | None = None,
    bench_df: pd.DataFrame | None = None,
    *,
    night_lev: float = 1.0,
    day_lev: float = 1.0,
    margin_rate: float = DEFAULT_MARGIN_RATE,
    use_cash: bool = True,
    cost_bps: float = DEFAULT_COST_BPS,
    borrow_rate: float = DEFAULT_BORROW_RATE,
    tax_rate: float = 0.0,
    vix_max: float | None = None,
) -> pd.DataFrame:
    """Build overnight, day, combined, and optional benchmark series on shared dates."""
    frames = [night_df, day_df]
    if bench_df is not None:
        frames.append(bench_df)
    dates = _align_on_dates(frames)
    night = dates.merge(night_df, on="Date", how="left")
    day = dates.merge(day_df, on="Date", how="left")
    cash_leg = _align_cash(dates, cash if use_cash else None)
    cal_days = dates["Date"].diff().dt.days.fillna(1).clip(lower=1)

    skip = pd.Series(False, index=dates.index)
    if vix_max and vix is not None and not vix.empty:
        vx = dates.merge(vix, on="Date", how="left")["vix"].ffill()
        skip = vx.shift(1).gt(float(vix_max)).fillna(False)

    night_only = _session_pnl(
        night["overnight_return"], cash_leg["cash_overnight"], night_lev, cal_days,
        overnight=True, margin_rate=margin_rate, borrow_rate=borrow_rate, cost_bps=cost_bps, skip=skip,
    )
    day_only = _session_pnl(
        day["intraday_return"], cash_leg["cash_intraday"], day_lev, cal_days,
        overnight=False, margin_rate=margin_rate, borrow_rate=borrow_rate, cost_bps=cost_bps,
    )
    # Full sleeves: traded session plus cash in the idle session.
    overnight = night_only + (cash_leg["cash_intraday"] if night_lev != 0 else 0.0)
    overnight = overnight.where(~skip, cash_leg["cash_overnight"] + cash_leg["cash_intraday"])
    intraday = day_only + (cash_leg["cash_overnight"] if day_lev != 0 else 0.0)
    combined = night_only + day_only

    if bench_df is not None:
        bench = dates.merge(bench_df, on="Date", how="left")["buy_hold_return"].fillna(0.0)
        if not dates.empty:
            trip = 2 * (cost_bps / 10_000)
            bench = bench.copy()
            bench.iloc[0] -= trip / 2
            bench.iloc[-1] -= trip / 2
    else:
        bench = pd.Series(0.0, index=dates.index)

    out = dates.copy()
    out["night_session"] = night_only
    out["day_session"] = day_only
    out["overnight_return"] = _after_tax(overnight, tax_rate)
    out["intraday_return"] = _after_tax(intraday, tax_rate)
    out["combined_return"] = _after_tax(combined, tax_rate)
    out["buy_hold_return"] = _after_tax(bench, tax_rate)
    out["overnight_index"] = (1 + out["overnight_return"]).cumprod()
    out["intraday_index"] = (1 + out["intraday_return"]).cumprod()
    out["combined_index"] = (1 + out["combined_return"]).cumprod()
    out["buy_hold_index"] = (1 + out["buy_hold_return"]).cumprod()
    return out


def _sharpe_array(returns: np.ndarray, min_obs: int) -> tuple[float, float] | None:
    """Return (robust rank score, plain Sharpe). Rank uses a volatility floor."""
    scored = _sharpe_columns(returns.reshape(-1, 1), min_obs)
    if scored is None:
        return None
    rank, sharpe, valid = scored
    if not valid[0]:
        return None
    return float(rank[0]), float(sharpe[0])


def _sharpe_columns(returns: np.ndarray, min_obs: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Column-wise robust rank and plain Sharpe. Invalid columns are marked False."""
    if returns.size == 0:
        return None
    finite = np.isfinite(returns)
    counts = finite.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        if finite.all():
            mean = returns.mean(axis=0)
            vol = returns.std(axis=0, ddof=1)
        else:
            filled = np.where(finite, returns, np.nan)
            mean = np.nanmean(filled, axis=0)
            vol = np.nanstd(filled, axis=0, ddof=1)
        scale = 252**0.5
        sharpe = mean / vol * scale
        rank = mean / np.maximum(vol, MIN_OPT_ANN_VOL / scale) * scale
    valid = (counts >= min_obs) & np.isfinite(mean) & np.isfinite(vol) & (vol > 0) & np.isfinite(sharpe) & np.isfinite(rank)
    return rank, sharpe, valid


def _session_matrices(
    df: pd.DataFrame,
    cash: pd.DataFrame | None,
    vix: pd.DataFrame | None,
    start: str,
    end: str,
    assumptions: dict,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    lookback = (pd.Timestamp(start) - pd.Timedelta(days=10)).strftime("%Y-%m-%d")
    base = (
        slice_range(df, lookback, end)
        .drop_duplicates("Date")
        .sort_values("Date")
        .reset_index(drop=True)
    )
    empty = np.array([], dtype="datetime64[ns]")
    if base.empty:
        return empty, np.empty((0, len(OPT_LEVS))), np.empty((0, len(OPT_LEVS)))

    cash_leg = _align_cash(base, cash if assumptions.get("use_cash", True) else None)
    cal_days = base["Date"].diff().dt.days.fillna(1).clip(lower=1)
    skip = pd.Series(False, index=base.index)
    vix_max = assumptions.get("vix_max")
    if vix_max and vix is not None and not vix.empty:
        vx = base[["Date"]].merge(vix, on="Date", how="left")["vix"].ffill()
        skip = vx.shift(1).gt(float(vix_max)).fillna(False)
    window = (base["Date"] >= start) & (base["Date"] <= end)
    dates = base.loc[window, "Date"].to_numpy(dtype="datetime64[ns]")
    kwargs = {
        "margin_rate": float(
            DEFAULT_MARGIN_RATE if assumptions.get("margin_rate") is None else assumptions.get("margin_rate")
        ),
        "borrow_rate": float(
            DEFAULT_BORROW_RATE if assumptions.get("borrow_rate") is None else assumptions.get("borrow_rate")
        ),
        "cost_bps": float(DEFAULT_COST_BPS if assumptions.get("cost_bps") is None else assumptions.get("cost_bps")),
    }
    night_asset = base["overnight_return"].to_numpy(dtype=float)
    day_asset = base["intraday_return"].to_numpy(dtype=float)
    cash_on = cash_leg["cash_overnight"].to_numpy(dtype=float)
    cash_day = cash_leg["cash_intraday"].to_numpy(dtype=float)
    cal = cal_days.to_numpy(dtype=float)
    skip_mask = skip.to_numpy(dtype=bool)
    in_window = window.to_numpy(dtype=bool)
    night_cols = []
    day_cols = []
    for lev in OPT_LEVS:
        night_cols.append(
            _session_array(
                night_asset, cash_on, lev, cal, overnight=True, skip=skip_mask, **kwargs
            )[in_window]
        )
        day_cols.append(
            _session_array(
                day_asset, cash_day, lev, cal, overnight=False, skip=None, **kwargs
            )[in_window]
        )
    return dates, np.column_stack(night_cols), np.column_stack(day_cols)


def _session_array(
    asset: np.ndarray,
    cash: np.ndarray,
    leverage: float,
    cal_days: np.ndarray,
    *,
    overnight: bool,
    margin_rate: float,
    borrow_rate: float,
    cost_bps: float,
    skip: np.ndarray | None = None,
) -> np.ndarray:
    lev = float(leverage or 0.0)
    mag = abs(lev)
    held = mag > 0
    if skip is not None:
        held = held & ~skip
    finance = (max(mag - 1.0, 0.0) * (margin_rate / 100) * cal_days / MARGIN_DAYCOUNT) if overnight else 0.0
    borrow = (mag * (borrow_rate / 100) * (cal_days if overnight else 1.0) / MARGIN_DAYCOUNT) if lev < 0 else 0.0
    cost = 2 * (cost_bps / 10_000) * mag
    pnl = lev * asset - finance - borrow - cost
    return np.where(held, pnl, cash)


def optimize_book(
    data_cache: dict[str, pd.DataFrame],
    cash: pd.DataFrame | None,
    vix: pd.DataFrame | None,
    start: str,
    end: str,
    **assumptions: float | bool | None,
) -> dict[str, float | str]:
    """Search tickers and 0.1x leverage steps for the best combined Sharpe."""
    tickers = [t for t, df in data_cache.items() if df is not None and not df.empty]
    fallback = {"night": tickers[0] if tickers else "", "day": tickers[0] if tickers else "", "night_lev": 1.0, "day_lev": 1.0, "sharpe": 0.0}
    if not tickers or not start or not end:
        return fallback

    tradeable = [t for t in tickers if t not in {CASH_PRIMARY, CASH_FALLBACK}] or tickers
    sessions = {
        symbol: _session_matrices(data_cache[symbol], cash, vix, start, end, assumptions)
        for symbol in tradeable
    }
    tax_rate = min(max(float(assumptions.get("tax_rate") or 0.0), 0.0), 100.0)
    best: dict[str, float | str] | None = None
    best_rank = float("-inf")
    cash_night = tradeable[0]
    cash_day = tradeable[0]

    for night in tradeable:
        n_dates, n_night, _n_day = sessions[night]
        if n_dates.size == 0:
            continue
        for day in tradeable:
            d_dates, _d_night, d_day = sessions[day]
            if d_dates.size == 0:
                continue
            common, n_idx, d_idx = np.intersect1d(n_dates, d_dates, return_indices=True)
            min_obs = min(MIN_OPT_OBS, max(5, int(common.size)))
            if common.size < 5:
                continue
            night_mat = n_night[n_idx]
            day_mat = d_day[d_idx]
            for i, night_lev in enumerate(OPT_LEVS):
                if night_lev == 0.0 and night != cash_night:
                    continue
                combo = night_mat[:, [i]] + day_mat
                if tax_rate:
                    combo = np.where(combo > 0, combo * (1 - tax_rate / 100), combo)
                scored = _sharpe_columns(combo, min_obs)
                if scored is None:
                    continue
                ranks, sharpes, valid = scored
                for j, day_lev in enumerate(OPT_LEVS):
                    if not valid[j]:
                        continue
                    if day_lev == 0.0 and day != cash_day:
                        continue
                    if night_lev == 0.0 and day_lev == 0.0:
                        continue
                    if float(ranks[j]) > best_rank:
                        best_rank = float(ranks[j])
                        best = {
                            "night": CASH_ASSET if night_lev == 0.0 else night,
                            "day": CASH_ASSET if day_lev == 0.0 else day,
                            "night_lev": night_lev,
                            "day_lev": day_lev,
                            "sharpe": float(sharpes[j]),
                        }
    return best or fallback


def _align_cash(df: pd.DataFrame, cash: pd.DataFrame | None) -> pd.DataFrame:
    base = df[["Date"]].reset_index(drop=True)
    out = base.copy()
    if cash is None or cash.empty:
        out["cash_overnight"] = 0.0
        out["cash_intraday"] = 0.0
        out["cash_buy_hold"] = 0.0
        return out
    merged = base.merge(
        cash[["Date", "overnight_return", "intraday_return", "buy_hold_return"]],
        on="Date",
        how="left",
    )
    out["cash_overnight"] = merged["overnight_return"].fillna(0.0).to_numpy()
    out["cash_intraday"] = merged["intraday_return"].fillna(0.0).to_numpy()
    out["cash_buy_hold"] = merged["buy_hold_return"].fillna(0.0).to_numpy()
    return out


def _after_tax(returns: pd.Series, tax_rate: float) -> pd.Series:
    tax = min(max(float(tax_rate), 0.0), 100.0) / 100
    if tax <= 0:
        return returns
    return returns.where(returns <= 0, returns * (1 - tax))


def apply_assumptions(
    df: pd.DataFrame,
    cash: pd.DataFrame | None = None,
    vix: pd.DataFrame | None = None,
    *,
    leverage: float = 1.0,
    margin_rate: float = DEFAULT_MARGIN_RATE,
    short_overnight: bool = False,
    short_intraday: bool = False,
    use_cash: bool = True,
    cost_bps: float = DEFAULT_COST_BPS,
    borrow_rate: float = DEFAULT_BORROW_RATE,
    tax_rate: float = 0.0,
    vix_max: float | None = None,
) -> pd.DataFrame:
    """Apply retail long/short, cash, costs, financing, tax, and optional VIX skip."""
    lev = max(float(leverage or 0.0), 0.0)
    margin = max(float(margin_rate or 0.0), 0.0) / 100
    borrow_frac = max(lev - 1.0, 0.0)
    cost = max(float(cost_bps or 0.0), 0.0) / 10_000
    loan = max(float(borrow_rate or 0.0), 0.0) / 100
    night_side = -1.0 if short_overnight else 1.0
    day_side = -1.0 if short_intraday else 1.0
    df = df.reset_index(drop=True)
    cal_days = df["Date"].diff().dt.days.fillna(1).clip(lower=1)
    cash_leg = _align_cash(df, cash if use_cash else None)

    overnight = night_side * df["overnight_return"]
    intraday = day_side * df["intraday_return"]
    hold = df["buy_hold_return"]

    skip = pd.Series(False, index=df.index)
    if vix_max and vix is not None and not vix.empty:
        vx = df[["Date"]].merge(vix, on="Date", how="left")["vix"].ffill()
        skip = vx.shift(1).gt(float(vix_max)).fillna(False)
        overnight = overnight.where(~skip, 0.0)
        hold = df["buy_hold_return"]  # buy & hold ignores the overnight VIX skip

    # Risky leg is levered; idle cash stays at 1x equity.
    overnight_cash = cash_leg["cash_intraday"] + cash_leg["cash_overnight"].where(skip, 0.0)
    overnight = lev * overnight + overnight_cash
    intraday = lev * intraday + cash_leg["cash_overnight"]

    finance_on = (borrow_frac * margin * cal_days / MARGIN_DAYCOUNT).where(~skip, 0.0)
    borrow_on = (loan * cal_days / MARGIN_DAYCOUNT * lev) if short_overnight else 0.0
    if short_overnight:
        borrow_on = pd.Series(borrow_on, index=df.index).where(~skip, 0.0)
    borrow_day = (loan / MARGIN_DAYCOUNT * lev) if short_intraday else 0.0
    trade_cost = 2 * cost * lev
    overnight_cost = pd.Series(trade_cost, index=df.index).where(~skip, 0.0)

    out = df[["Date"]].copy()
    out["overnight_return"] = _after_tax(overnight - finance_on - borrow_on - overnight_cost, tax_rate)
    out["intraday_return"] = _after_tax(intraday - borrow_day - trade_cost, tax_rate)
    bh_finance = borrow_frac * margin * cal_days / MARGIN_DAYCOUNT
    out["buy_hold_return"] = _after_tax(lev * hold - bh_finance, tax_rate)
    return _with_indices(out)


def apply_round_trip_cost(df: pd.DataFrame, cost_bps: float, leverage: float) -> pd.DataFrame:
    """Charge buy-and-hold entry and exit once over the selected window."""
    if df.empty:
        return df
    out = df.copy().reset_index(drop=True)
    cost = max(float(cost_bps or 0.0), 0.0) / 10_000 * max(float(leverage or 0.0), 0.0)
    out.loc[0, "buy_hold_return"] -= cost
    out.loc[len(out) - 1, "buy_hold_return"] -= cost
    return _with_indices(out.drop(columns=["overnight_index", "intraday_index", "buy_hold_index"], errors="ignore"))


def load_vix() -> pd.DataFrame | None:
    try:
        raw = yf.download(VIX_SYMBOL, start=START, interval="1d", progress=False, auto_adjust=True, threads=False)
    except Exception as exc:
        log.warning("VIX: %s", exc)
        return None
    ohlc = _to_ohlc(_extract_symbol(raw, VIX_SYMBOL))
    if ohlc is None or ohlc.empty:
        return None
    return ohlc[["Date", "Close"]].rename(columns={"Close": "vix"})


def load_cash_frame() -> pd.DataFrame | None:
    """SGOV when available, BIL before SGOV inception."""
    sgov = fetch_symbol(CASH_PRIMARY)
    bil = fetch_symbol(CASH_FALLBACK)
    if sgov is None:
        return bil
    if bil is None:
        return sgov
    pre = bil[bil["Date"] < sgov["Date"].iloc[0]]
    return pd.concat([pre, sgov], ignore_index=True)


def load_market_data() -> dict[str, pd.DataFrame | None]:
    return {"cash": load_cash_frame(), "vix": load_vix()}


def fetch_symbol(symbol: str) -> pd.DataFrame | None:
    """Download one symbol and return strategy frame, or None on failure."""
    try:
        raw = yf.download(
            symbol,
            start=START,
            interval="1d",
            progress=False,
            auto_adjust=True,
            threads=False,
        )
    except Exception as exc:
        log.warning("%s: %s", symbol, exc)
        return None

    ohlc = _to_ohlc(_extract_symbol(raw, symbol))
    if ohlc is None or ohlc.empty:
        log.warning("%s: no usable OHLC", symbol)
        return None

    strategies = calculate_daily_strategies(ohlc)
    log.info(
        "%s: %s days (%s → %s)",
        symbol,
        len(strategies),
        strategies["Date"].iloc[0].date(),
        strategies["Date"].iloc[-1].date(),
    )
    return strategies


def load_all_data(tickers: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """Batch-download tickers and precompute strategy series."""
    tickers = list(dict.fromkeys(tickers or load_tickers()))
    if not tickers:
        return {}

    log.info("Downloading %s", ", ".join(tickers))
    try:
        raw = yf.download(
            tickers,
            start=START,
            interval="1d",
            progress=False,
            auto_adjust=True,
            threads=True,
            group_by="ticker",
        )
    except Exception as exc:
        log.warning("Batch download failed (%s); falling back to per-symbol", exc)
        return {t: df for t in tickers if (df := fetch_symbol(t)) is not None}

    cache: dict[str, pd.DataFrame] = {}
    for symbol in tickers:
        try:
            ohlc = _to_ohlc(_extract_symbol(raw, symbol))
            if ohlc is None or ohlc.empty:
                log.warning("%s: no usable OHLC", symbol)
                continue
            cache[symbol] = calculate_daily_strategies(ohlc)
            df = cache[symbol]
            log.info(
                "%s: %s days (%s → %s)",
                symbol,
                len(df),
                df["Date"].iloc[0].date(),
                df["Date"].iloc[-1].date(),
            )
        except Exception as exc:
            log.warning("%s: %s", symbol, exc)
    return cache


def refresh_cache(
    data_cache: dict[str, pd.DataFrame],
    name_cache: dict[str, str],
    tickers: list[str] | None = None,
) -> list[str]:
    """Reload price data and names into existing cache dicts. Returns loaded symbols."""
    fresh = load_all_data(tickers or list(data_cache) or load_tickers())
    data_cache.clear()
    data_cache.update(fresh)
    name_cache.clear()
    name_cache.update(load_names(list(data_cache)))
    return list(data_cache)


def calculate_date_range(period: str, data_cache: dict[str, pd.DataFrame]) -> tuple[str, str]:
    """Return (start, end) ISO dates for a named period."""
    latest = max(
        (df["Date"].max() for df in data_cache.values() if not df.empty),
        default=pd.Timestamp.now(),
    )
    end = pd.Timestamp(latest)

    if period == "ytd":
        prev = [
            df.loc[df["Date"].dt.year == end.year - 1, "Date"].max()
            for df in data_cache.values()
            if not df.empty and (df["Date"].dt.year == end.year - 1).any()
        ]
        start = max(prev) if prev else pd.Timestamp(year=end.year, month=1, day=1)
    elif period in {"1y", "3y", "5y", "10y"}:
        start = end - pd.DateOffset(years=int(period[:-1]))
    else:
        start = end - pd.DateOffset(years=1)

    return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")


def slice_range(df: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    mask = (df["Date"] >= start) & (df["Date"] <= end)
    return df.loc[mask]


def calculate_metrics(df: pd.DataFrame, start: str, end: str) -> dict[str, dict[str, float]]:
    filtered = slice_range(df, start, end)
    empty = {"return": 0.0, "ann_return": 0.0, "sharpe": 0.0}
    keys = ("combined", "overnight", "intraday", "buy_hold")
    if filtered.empty:
        return {key: empty.copy() for key in keys}

    span_days = max(int((filtered["Date"].iloc[-1] - filtered["Date"].iloc[0]).days), 1)
    years = span_days / 365.25

    def for_strategy(index_col: str, return_col: str) -> dict[str, float]:
        growth = float(filtered[index_col].iloc[-1] / filtered[index_col].iloc[0])
        total = (growth - 1) * 100
        ann = (growth ** (1 / years) - 1) * 100 if growth > 0 else -100.0
        rets = filtered[return_col]
        vol = float(rets.std())
        sharpe = float(rets.mean() / vol * (252**0.5)) if vol > 0 else 0.0
        return {"return": total, "ann_return": ann, "sharpe": sharpe}

    out = {}
    for key in keys:
        index_col, return_col = f"{key}_index", f"{key}_return"
        if index_col in filtered.columns:
            out[key] = for_strategy(index_col, return_col)
        else:
            out[key] = empty.copy()
    return out


def get_cumulative_series(df: pd.DataFrame) -> pd.DataFrame:
    cols = ["Date", "combined", "overnight", "intraday", "buy_hold"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    out = {"Date": df["Date"]}
    for key in cols[1:]:
        index_col = f"{key}_index"
        out[key] = df[index_col] / df[index_col].iloc[0] - 1 if index_col in df.columns else 0.0
    return pd.DataFrame(out)
