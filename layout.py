"""Layout and callbacks for the Dash application."""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import plotly.graph_objs as go
from dash import Dash, Input, Output, State, ctx, dcc, html, no_update

from data_utils import (
    DEFAULT_BORROW_RATE,
    DEFAULT_COST_BPS,
    CASH_ASSET,
    DEFAULT_MARGIN_RATE,
    build_book,
    cache_lock,
    calculate_date_range,
    calculate_metrics,
    dropdown_options,
    session_dropdown_options,
    fetch_symbol,
    get_cumulative_series,
    load_market_data,
    load_tickers,
    normalize_ticker,
    optimize_book,
    refresh_cache,
    resolve_name,
    save_tickers,
)

log = logging.getLogger(__name__)

PERIODS = ("ytd", "1y", "3y", "5y", "10y", "custom")
COLORS = {
    "combined": "#1a1a1a",
    "overnight": "#2c3e50",
    "intraday": "#8a8a8a",
    "buy_hold": "#4a4a4a",
}


def _label(text: str, tip: str, html_for: str | None = None) -> html.Label:
    kwargs = {"className": "control-label", "title": tip}
    if html_for:
        kwargs["htmlFor"] = html_for
    return html.Label(text, **kwargs)


def _num(id_: str, value: float, *, min_v: float, max_v: float, step: float) -> dcc.Input:
    return dcc.Input(
        id=id_,
        type="number",
        min=min_v,
        max=max_v,
        step=step,
        value=value,
        debounce=True,
        className="finance-input",
    )


def create_layout(
    app: Dash,
    data_cache: dict[str, pd.DataFrame],
    name_cache: dict[str, str],
    market_cache: dict[str, pd.DataFrame | None],
) -> html.Div:
    tickers = list(data_cache) or load_tickers()
    options = dropdown_options(tickers, name_cache)
    session_options = session_dropdown_options(tickers, name_cache)
    first = tickers[0] if tickers else None
    bench = "SPY" if "SPY" in tickers else first
    start, end = calculate_date_range("1y", data_cache)

    layout = html.Div(
        className="container",
        children=[
            html.Div(
                className="header",
                children=[
                    html.H1("Day vs Night Returns", className="title"),
                    html.P("Overnight and day assets, signed leverage, optional benchmark", className="subtitle"),
                ],
            ),
            html.Div(
                className="controls",
                children=[
                    html.Div(
                        className="control-group control-group-ticker",
                        children=[
                            _label("Night asset", "Ticker held from close to next open. Cash parks the session in SGOV/BIL."),
                            dcc.Dropdown(id="night-ticker", options=session_options, value=first, clearable=False, searchable=True, className="custom-dropdown"),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Night lev", "Signed leverage. 1 = long 1x, -1 = short 1x, 0 = cash. Overnight Reg T is typically 2x.", "night-lev"),
                            _num("night-lev", 1, min_v=-2, max_v=2, step=0.1),
                        ],
                    ),
                    html.Div(
                        className="control-group control-group-ticker",
                        children=[
                            _label("Day asset", "Ticker held from open to close. Cash parks the session in SGOV/BIL."),
                            dcc.Dropdown(id="day-ticker", options=session_options, value=first, clearable=False, searchable=True, className="custom-dropdown"),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Day lev", "Signed leverage for the day session. Negative is short.", "day-lev"),
                            _num("day-lev", 1, min_v=-2, max_v=2, step=0.1),
                        ],
                    ),
                    html.Div(
                        className="control-group",
                        children=[
                            html.Label("Period", className="control-label"),
                            html.Div(
                                className="period-controls",
                                children=[
                                    html.Div(
                                        className="period-buttons",
                                        children=[
                                            html.Button(
                                                p.upper(),
                                                id=f"btn-{p}",
                                                className="period-btn" + (" period-btn-active" if p == "1y" else ""),
                                                n_clicks=0,
                                            )
                                            for p in PERIODS
                                        ],
                                    ),
                                    dcc.DatePickerRange(
                                        id="date-range",
                                        start_date=start,
                                        end_date=end,
                                        display_format="YYYY-MM-DD",
                                        className="date-picker date-picker-hidden",
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="controls assumptions",
                children=[
                    html.Div(
                        className="control-group control-group-ticker",
                        children=[
                            html.Label("Tickers", className="control-label"),
                            html.Div(
                                className="ticker-row",
                                children=[
                                    dcc.Input(id="ticker-input", type="text", placeholder="Add", debounce=False, n_submit=0, className="ticker-input"),
                                    html.Button("Add", id="btn-add", className="ticker-btn", n_clicks=0),
                                    html.Button("Remove", id="btn-remove", className="ticker-btn", n_clicks=0),
                                    html.Button("Refresh", id="btn-refresh", className="ticker-btn ticker-btn-refresh", n_clicks=0),
                                ],
                            ),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Margin %", "Schwab small-account debit rate. Charged only on overnight loans.", "margin-input"),
                            _num("margin-input", DEFAULT_MARGIN_RATE, min_v=0, max_v=50, step=0.001),
                        ],
                    ),
                    html.Div(
                        className="control-group",
                        children=[
                            _label("Cash", "Idle cash earns SGOV/BIL. SGOV is used when available, otherwise BIL."),
                            dcc.Dropdown(
                                id="cash-dropdown",
                                options=[{"label": "SGOV", "value": "sgov"}, {"label": "None", "value": "none"}],
                                value="sgov",
                                clearable=False,
                                searchable=False,
                                className="custom-dropdown compact-dropdown",
                            ),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Cost bp", "Spread/slippage per side.", "cost-input"),
                            _num("cost-input", DEFAULT_COST_BPS, min_v=0, max_v=50, step=0.1),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Borrow %", "Annual stock-loan fee when leverage is negative.", "borrow-input"),
                            _num("borrow-input", DEFAULT_BORROW_RATE, min_v=0, max_v=50, step=0.01),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Tax %", "Simplified short-term tax on winning days. 0 = pre-tax.", "tax-input"),
                            _num("tax-input", 0, min_v=0, max_v=60, step=1),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Skip VIX", "Skip overnight when prior VIX close is above this. 0 = off.", "vix-input"),
                            _num("vix-input", 0, min_v=0, max_v=100, step=1),
                        ],
                    ),
                    html.Div(
                        className="control-group",
                        children=[
                            _label("Benchmark", "Show buy & hold of a selected ticker."),
                            html.Div(
                                className="ticker-row",
                                children=[
                                    dcc.Checklist(
                                        id="bench-toggle",
                                        options=[{"label": "On", "value": "on"}],
                                        value=["on"],
                                        className="bench-toggle",
                                    ),
                                    dcc.Dropdown(
                                        id="bench-ticker",
                                        options=options,
                                        value=bench,
                                        clearable=False,
                                        searchable=True,
                                        className="custom-dropdown compact-dropdown",
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(id="ticker-status", className="ticker-status"),
            html.Div(id="current-period", children="1y", style={"display": "none"}),
            dcc.Store(id="data-revision", data=0),
            html.Div(
                className="graph-wrap",
                children=[
                    dcc.Loading(
                        id="loading",
                        type="default",
                        children=[
                            dcc.Graph(
                                id="perf-graph",
                                className="graph",
                                responsive=True,
                                style={"height": "100%", "width": "100%"},
                                config={"displayModeBar": False, "displaylogo": False, "responsive": True},
                            )
                        ],
                    )
                ],
            ),
            html.Div(id="metrics-container", className="metrics-container"),
            html.Div(
                className="optimizer",
                children=[
                    html.Button("Optimize Sharpe", id="btn-optimize", className="ticker-btn ticker-btn-refresh", n_clicks=0),
                    html.Button("Apply best", id="btn-apply", className="ticker-btn", n_clicks=0),
                    dcc.Loading(
                        html.Div(id="opt-result", className="opt-result", children="Searches all tickers and leverage −2…2 in 0.1x steps. 0 is cash."),
                        type="dot",
                    ),
                    dcc.Store(id="opt-store"),
                ],
            ),
            html.P(
                "Hover a label for assumptions. Negative leverage is short. Combined = night session + day session.",
                className="footnote",
            ),
        ],
    )
    register_callbacks(app, data_cache, name_cache, market_cache)
    return layout


def _period_classes(active: str) -> list[str]:
    return ["period-btn period-btn-active" if p == active else "period-btn" for p in PERIODS]


def _leg_text(ticker: str, lev: float | None) -> str:
    value = 0.0 if lev is None else float(lev)
    if ticker == CASH_ASSET or abs(value) < 1e-12:
        return "cash"
    return f"{ticker} {value:+.1f}x"


def _leg_frame(
    symbol: str | None,
    other: str | None,
    data_cache: dict[str, pd.DataFrame],
    market_cache: dict[str, pd.DataFrame | None],
) -> pd.DataFrame | None:
    if symbol in data_cache:
        return data_cache[symbol]
    if other in data_cache:
        return data_cache[other]
    cash = market_cache.get("cash")
    if cash is not None and not cash.empty:
        return cash
    return None


def _assumptions(margin, cash_mode, cost, borrow, tax, vix) -> dict:
    return {
        "margin_rate": DEFAULT_MARGIN_RATE if margin is None else margin,
        "use_cash": cash_mode != "none",
        "cost_bps": DEFAULT_COST_BPS if cost is None else cost,
        "borrow_rate": DEFAULT_BORROW_RATE if borrow is None else borrow,
        "tax_rate": 0.0 if tax is None else tax,
        "vix_max": None if not vix else vix,
    }


def register_callbacks(
    app: Dash,
    data_cache: dict[str, pd.DataFrame],
    name_cache: dict[str, str],
    market_cache: dict[str, pd.DataFrame | None],
) -> None:
    @app.callback(
        Output("current-period", "children"),
        Output("date-range", "className"),
        Output("date-range", "start_date"),
        Output("date-range", "end_date"),
        *[Output(f"btn-{p}", "className") for p in PERIODS],
        *[Input(f"btn-{p}", "n_clicks") for p in PERIODS],
        State("current-period", "children"),
        State("date-range", "start_date"),
        State("date-range", "end_date"),
        prevent_initial_call=False,
    )
    def update_period(*args: Any):
        current, start, end = args[-3], args[-2], args[-1]
        triggered = ctx.triggered_id
        period = triggered.removeprefix("btn-") if triggered else (current or "1y")
        if period == "custom":
            start = start or calculate_date_range("1y", data_cache)[0]
            end = end or calculate_date_range("1y", data_cache)[1]
            picker_class = "date-picker"
        else:
            start, end = calculate_date_range(period, data_cache)
            picker_class = "date-picker date-picker-hidden"
        return period, picker_class, start, end, *_period_classes(period)

    @app.callback(
        Output("night-ticker", "options"),
        Output("day-ticker", "options"),
        Output("bench-ticker", "options"),
        Output("night-ticker", "value", allow_duplicate=True),
        Output("day-ticker", "value", allow_duplicate=True),
        Output("bench-ticker", "value"),
        Output("ticker-status", "children"),
        Output("ticker-input", "value"),
        Output("data-revision", "data"),
        Input("btn-add", "n_clicks"),
        Input("btn-remove", "n_clicks"),
        Input("btn-refresh", "n_clicks"),
        Input("ticker-input", "n_submit"),
        State("ticker-input", "value"),
        State("night-ticker", "value"),
        State("day-ticker", "value"),
        State("bench-ticker", "value"),
        State("data-revision", "data"),
        prevent_initial_call=True,
    )
    def manage_tickers(_add, _remove, _refresh, _submit, new_ticker, night, day, bench, revision):
        revision = (revision or 0) + 1
        triggered = ctx.triggered_id

        def pack(tickers, n, d, b, status, inp, rev):
            sess = session_dropdown_options(tickers, name_cache)
            bench_opts = dropdown_options(tickers, name_cache)
            return sess, sess, bench_opts, n, d, b, status, inp, rev

        with cache_lock:
            tickers = list(data_cache) or load_tickers()
            if triggered in {"btn-add", "ticker-input"}:
                symbol = normalize_ticker(new_ticker)
                if not symbol:
                    return pack(tickers, no_update, no_update, no_update, "Enter a valid ticker symbol", no_update, no_update)
                if symbol in data_cache:
                    return pack(tickers, symbol, day, bench, f"{symbol} already loaded", "", no_update)
                df = fetch_symbol(symbol)
                if df is None:
                    return pack(tickers, no_update, no_update, no_update, f"Could not load {symbol}", no_update, no_update)
                data_cache[symbol] = df
                name_cache[symbol] = resolve_name(symbol)
                tickers = list(data_cache)
                save_tickers(tickers)
                return pack(tickers, symbol, day, bench, f"Added {symbol}", "", revision)

            if triggered == "btn-remove":
                if not night or night == CASH_ASSET or night not in data_cache:
                    return pack(tickers, no_update, no_update, no_update, "Nothing to remove", no_update, no_update)
                if len(data_cache) <= 1:
                    return pack(tickers, no_update, no_update, no_update, "Keep at least one ticker", no_update, no_update)
                del data_cache[night]
                name_cache.pop(night, None)
                tickers = list(data_cache)
                save_tickers(tickers)
                fallback = tickers[0]
                return pack(
                    tickers,
                    fallback,
                    day if day in tickers else fallback,
                    bench if bench in tickers else fallback,
                    f"Removed {night}",
                    no_update,
                    revision,
                )

            loaded = refresh_cache(data_cache, name_cache, list(data_cache) or load_tickers())
            market_cache.update(load_market_data())
            if not loaded:
                return pack([], None, None, None, "Refresh failed — no data", no_update, revision)
            save_tickers(loaded)
            fallback = loaded[0]
            return pack(
                loaded,
                night if night == CASH_ASSET or night in loaded else fallback,
                day if day == CASH_ASSET or day in loaded else fallback,
                bench if bench in loaded else fallback,
                f"Refreshed {len(loaded)} tickers",
                no_update,
                revision,
            )

    @app.callback(
        Output("perf-graph", "figure"),
        Output("metrics-container", "children"),
        Input("night-ticker", "value"),
        Input("day-ticker", "value"),
        Input("night-lev", "value"),
        Input("day-lev", "value"),
        Input("date-range", "start_date"),
        Input("date-range", "end_date"),
        Input("data-revision", "data"),
        Input("margin-input", "value"),
        Input("cash-dropdown", "value"),
        Input("cost-input", "value"),
        Input("borrow-input", "value"),
        Input("tax-input", "value"),
        Input("vix-input", "value"),
        Input("bench-toggle", "value"),
        Input("bench-ticker", "value"),
    )
    def update_dashboard(
        night, day, night_lev, day_lev, start, end, _revision,
        margin, cash_mode, cost, borrow, tax, vix, bench_on, bench,
    ):
        with cache_lock:
            night_df = _leg_frame(night, day, data_cache, market_cache)
            day_df = _leg_frame(day, night, data_cache, market_cache)
            if night_df is None or day_df is None:
                return _empty_figure("No data available"), html.Div()
            if not start or not end:
                return _empty_figure("Select date range"), html.Div()
            try:
                show_bench = bool(bench_on) and bench in data_cache
                book = build_book(
                    night_df,
                    day_df,
                    market_cache.get("cash"),
                    market_cache.get("vix"),
                    data_cache[bench] if show_bench else None,
                    night_lev=0.0 if night == CASH_ASSET else (1.0 if night_lev is None else night_lev),
                    day_lev=0.0 if day == CASH_ASSET else (1.0 if day_lev is None else day_lev),
                    **_assumptions(margin, cash_mode, cost, borrow, tax, vix),
                )
                window = book[(book["Date"] >= start) & (book["Date"] <= end)]
                if window.empty:
                    return _empty_figure("No data in range"), html.Div()
                return (
                    _performance_figure(get_cumulative_series(window), show_bench, bench),
                    _metrics_display(calculate_metrics(window, start, end), show_bench, bench),
                )
            except Exception as exc:
                log.exception("Dashboard update failed")
                return _empty_figure(f"Error: {exc}"), html.Div()

    @app.callback(
        Output("opt-result", "children"),
        Output("opt-store", "data"),
        Input("btn-optimize", "n_clicks"),
        State("date-range", "start_date"),
        State("date-range", "end_date"),
        State("margin-input", "value"),
        State("cash-dropdown", "value"),
        State("cost-input", "value"),
        State("borrow-input", "value"),
        State("tax-input", "value"),
        State("vix-input", "value"),
        prevent_initial_call=True,
    )
    def run_optimize(_n, start, end, margin, cash_mode, cost, borrow, tax, vix):
        if not start or not end:
            return "Select a date range first.", no_update
        try:
            with cache_lock:
                best = optimize_book(
                    data_cache,
                    market_cache.get("cash"),
                    market_cache.get("vix"),
                    start,
                    end,
                    **_assumptions(margin, cash_mode, cost, borrow, tax, vix),
                )
        except Exception:
            log.exception("Optimizer failed")
            return "Optimizer failed.", no_update
        text = (
            f"Best Sharpe {best['sharpe']:.2f}: "
            f"night {_leg_text(best['night'], best['night_lev'])}, "
            f"day {_leg_text(best['day'], best['day_lev'])}"
        )
        return text, best

    @app.callback(
        Output("night-ticker", "value", allow_duplicate=True),
        Output("day-ticker", "value", allow_duplicate=True),
        Output("night-lev", "value"),
        Output("day-lev", "value"),
        Input("btn-apply", "n_clicks"),
        State("opt-store", "data"),
        prevent_initial_call=True,
    )
    def apply_best(_n, best):
        if not best:
            return no_update, no_update, no_update, no_update
        night = CASH_ASSET if best.get("night") == CASH_ASSET or float(best.get("night_lev") or 0) == 0 else best["night"]
        day = CASH_ASSET if best.get("day") == CASH_ASSET or float(best.get("day_lev") or 0) == 0 else best["day"]
        night_lev = 0.0 if night == CASH_ASSET else best["night_lev"]
        day_lev = 0.0 if day == CASH_ASSET else best["day_lev"]
        return night, day, night_lev, day_lev


def _empty_figure(message: str) -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(
        text=message, xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
        font=dict(size=13, color="#999"),
    )
    fig.update_layout(
        template="plotly_white",
        xaxis=dict(visible=False),
        yaxis=dict(visible=False),
        autosize=True,
        margin=dict(t=8, b=8, l=8, r=8),
        paper_bgcolor="white",
        plot_bgcolor="white",
    )
    return fig


def _performance_figure(data: pd.DataFrame, show_bench: bool, bench: str | None) -> go.Figure:
    fig = go.Figure()
    traces = [
        ("combined", "Combined", "solid"),
        ("overnight", "Overnight", "solid"),
        ("intraday", "Day", "solid"),
    ]
    if show_bench:
        traces.append(("buy_hold", f"{bench} buy & hold", "dash"))
    for key, name, dash in traces:
        fig.add_trace(
            go.Scatter(
                x=data["Date"],
                y=data[key] * 100,
                mode="lines",
                name=name,
                line=dict(color=COLORS[key], width=2.5, dash=dash),
                hovertemplate=f"<b>{name}</b><br>%{{y:.2f}}%<extra></extra>",
            )
        )
    fig.update_layout(
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0, font=dict(size=11)),
        xaxis=dict(showgrid=True, gridcolor="#f0f0f0", zeroline=False, title=""),
        yaxis=dict(
            title="Cumulative Return (%)",
            showgrid=True,
            gridcolor="#f0f0f0",
            zeroline=True,
            zerolinecolor="#d0d0d0",
            zerolinewidth=1,
            title_font=dict(size=12),
        ),
        hovermode="x unified",
        autosize=True,
        margin=dict(t=28, b=32, l=64, r=12),
        plot_bgcolor="white",
        paper_bgcolor="white",
    )
    return fig


def _metrics_display(metrics: dict[str, dict[str, float]], show_bench: bool, bench: str | None) -> html.Div:
    cards = [
        ("combined", "Combined", "Night + day", "metric-card-overnight"),
        ("overnight", "Overnight", "Close → Open", "metric-card-intraday"),
        ("intraday", "Day", "Open → Close", "metric-card-intraday"),
    ]
    if show_bench:
        cards.append(("buy_hold", f"{bench} B&H", "Close → Close", "metric-card-buyhold"))
    return html.Div(
        className="metrics-grid" + (" metrics-grid-4" if show_bench else ""),
        children=[
            html.Div(
                className=f"metric-card {css}",
                children=[
                    html.Div(label, className="metric-label"),
                    html.Div(f"{metrics[key]['ann_return']:+.2f}%", className="metric-value"),
                    html.Div(
                        f"Total {metrics[key]['return']:+.2f}%  ·  Sharpe {metrics[key]['sharpe']:.2f}",
                        className="metric-sharpe",
                    ),
                    html.Div(subtitle, className="metric-subtitle"),
                ],
            )
            for key, label, subtitle, css in cards
        ],
    )
