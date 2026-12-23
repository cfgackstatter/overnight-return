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
    DEFAULT_MARGIN_RATE,
    apply_assumptions,
    apply_round_trip_cost,
    cache_lock,
    calculate_date_range,
    calculate_metrics,
    dropdown_options,
    fetch_symbol,
    get_cumulative_series,
    load_market_data,
    load_tickers,
    normalize_ticker,
    refresh_cache,
    resolve_name,
    save_tickers,
    slice_range,
)

log = logging.getLogger(__name__)

PERIODS = ("ytd", "1y", "3y", "5y", "10y", "custom")
COLORS = {"overnight": "#1a1a1a", "intraday": "#8a8a8a", "buy_hold": "#4a4a4a"}


def _label(text: str, tip: str, html_for: str | None = None) -> html.Label:
    kwargs = {"className": "control-label", "title": tip}
    if html_for:
        kwargs["htmlFor"] = html_for
    return html.Label(text, **kwargs)


def create_layout(
    app: Dash,
    data_cache: dict[str, pd.DataFrame],
    name_cache: dict[str, str],
    market_cache: dict[str, pd.DataFrame | None],
) -> html.Div:
    tickers = list(data_cache) or load_tickers()
    start, end = calculate_date_range("1y", data_cache)

    layout = html.Div(
        className="container",
        children=[
            html.Div(
                className="header",
                children=[
                    html.H1("Day vs Night Returns", className="title"),
                    html.P(
                        "Overnight vs intraday vs buy & hold",
                        className="subtitle",
                    ),
                ],
            ),
            html.Div(
                className="controls",
                children=[
                    html.Div(
                        className="control-group control-group-ticker",
                        children=[
                            html.Label("Ticker", className="control-label", htmlFor="symbol-dropdown"),
                            html.Div(
                                className="ticker-row",
                                children=[
                                    dcc.Dropdown(
                                        id="symbol-dropdown",
                                        options=dropdown_options(tickers, name_cache),
                                        value=tickers[0] if tickers else None,
                                        clearable=False,
                                        searchable=True,
                                        className="custom-dropdown",
                                    ),
                                    dcc.Input(
                                        id="ticker-input",
                                        type="text",
                                        placeholder="Add",
                                        debounce=False,
                                        n_submit=0,
                                        className="ticker-input",
                                    ),
                                    html.Button("Add", id="btn-add", className="ticker-btn", n_clicks=0),
                                    html.Button("Remove", id="btn-remove", className="ticker-btn", n_clicks=0),
                                    html.Button(
                                        "Refresh",
                                        id="btn-refresh",
                                        className="ticker-btn ticker-btn-refresh",
                                        n_clicks=0,
                                    ),
                                ],
                            ),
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
                                                className="period-btn"
                                                + (" period-btn-active" if p == "1y" else ""),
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
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Leverage", "1 = no borrowed money. Overnight Reg T is typically 2x.", "leverage-input"),
                            dcc.Input(
                                id="leverage-input",
                                type="number",
                                min=0,
                                max=4,
                                step=0.1,
                                value=1,
                                debounce=True,
                                className="finance-input",
                            ),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Margin %", "Schwab small-account debit rate. Charged only on overnight loans.", "margin-input"),
                            dcc.Input(
                                id="margin-input",
                                type="number",
                                min=0,
                                max=50,
                                step=0.001,
                                value=DEFAULT_MARGIN_RATE,
                                debounce=True,
                                className="finance-input",
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="controls assumptions",
                children=[
                    html.Div(
                        className="control-group",
                        children=[
                            _label("Night", "Long or short the overnight session. Default is long."),
                            dcc.Dropdown(
                                id="night-dropdown",
                                options=[{"label": "Long", "value": "long"}, {"label": "Short", "value": "short"}],
                                value="long",
                                clearable=False,
                                searchable=False,
                                className="custom-dropdown compact-dropdown",
                            ),
                        ],
                    ),
                    html.Div(
                        className="control-group",
                        children=[
                            _label("Day", "Long or short the intraday session. Default is long."),
                            dcc.Dropdown(
                                id="day-dropdown",
                                options=[{"label": "Long", "value": "long"}, {"label": "Short", "value": "short"}],
                                value="long",
                                clearable=False,
                                searchable=False,
                                className="custom-dropdown compact-dropdown",
                            ),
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
                            _label("Cost bp", "Spread/slippage per side. Schwab and IB charge $0 commission on US ETFs.", "cost-input"),
                            dcc.Input(id="cost-input", type="number", min=0, max=50, step=0.1, value=DEFAULT_COST_BPS, debounce=True, className="finance-input"),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Borrow %", "Annual stock-loan fee, used when Night or Day is Short.", "borrow-input"),
                            dcc.Input(id="borrow-input", type="number", min=0, max=50, step=0.01, value=DEFAULT_BORROW_RATE, debounce=True, className="finance-input"),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Tax %", "Simplified short-term tax on winning days. 0 = pre-tax.", "tax-input"),
                            dcc.Input(id="tax-input", type="number", min=0, max=60, step=1, value=0, debounce=True, className="finance-input"),
                        ],
                    ),
                    html.Div(
                        className="control-group finance-field",
                        children=[
                            _label("Skip VIX", "Skip overnight when prior VIX close is above this. 0 = off.", "vix-input"),
                            dcc.Input(id="vix-input", type="number", min=0, max=100, step=1, value=0, debounce=True, className="finance-input"),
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
            html.P(
                "Hover a label for assumptions. Defaults: long overnight and day, 1x, SGOV cash, 1 bp cost.",
                className="footnote",
            ),
        ],
    )
    register_callbacks(app, data_cache, name_cache, market_cache)
    return layout


def _period_classes(active: str) -> list[str]:
    return [
        "period-btn period-btn-active" if p == active else "period-btn"
        for p in PERIODS
    ]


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
        Output("symbol-dropdown", "options"),
        Output("symbol-dropdown", "value"),
        Output("ticker-status", "children"),
        Output("ticker-input", "value"),
        Output("data-revision", "data"),
        Input("btn-add", "n_clicks"),
        Input("btn-remove", "n_clicks"),
        Input("btn-refresh", "n_clicks"),
        Input("ticker-input", "n_submit"),
        State("ticker-input", "value"),
        State("symbol-dropdown", "value"),
        State("data-revision", "data"),
        prevent_initial_call=True,
    )
    def manage_tickers(_add, _remove, _refresh, _submit, new_ticker, current, revision):
        revision = (revision or 0) + 1
        triggered = ctx.triggered_id

        with cache_lock:
            tickers = list(data_cache) or load_tickers()

            if triggered in {"btn-add", "ticker-input"}:
                symbol = normalize_ticker(new_ticker)
                if not symbol:
                    return no_update, no_update, "Enter a valid ticker symbol", no_update, no_update
                if symbol in data_cache:
                    return (
                        dropdown_options(tickers, name_cache),
                        symbol,
                        f"{symbol} already loaded",
                        "",
                        no_update,
                    )
                df = fetch_symbol(symbol)
                if df is None:
                    return no_update, no_update, f"Could not load {symbol}", no_update, no_update
                data_cache[symbol] = df
                name_cache[symbol] = resolve_name(symbol)
                tickers = list(data_cache)
                save_tickers(tickers)
                return (
                    dropdown_options(tickers, name_cache),
                    symbol,
                    f"Added {symbol}",
                    "",
                    revision,
                )

            if triggered == "btn-remove":
                if not current or current not in data_cache:
                    return no_update, no_update, "Nothing to remove", no_update, no_update
                if len(data_cache) <= 1:
                    return no_update, no_update, "Keep at least one ticker", no_update, no_update
                del data_cache[current]
                name_cache.pop(current, None)
                tickers = list(data_cache)
                save_tickers(tickers)
                return (
                    dropdown_options(tickers, name_cache),
                    tickers[0],
                    f"Removed {current}",
                    no_update,
                    revision,
                )

            loaded = refresh_cache(data_cache, name_cache, list(data_cache) or load_tickers())
            market_cache.update(load_market_data())
            if not loaded:
                return [], None, "Refresh failed — no data", no_update, revision
            save_tickers(loaded)
            selected = current if current in loaded else loaded[0]
            return (
                dropdown_options(loaded, name_cache),
                selected,
                f"Refreshed {len(loaded)} tickers",
                no_update,
                revision,
            )

    @app.callback(
        Output("perf-graph", "figure"),
        Output("metrics-container", "children"),
        Input("symbol-dropdown", "value"),
        Input("date-range", "start_date"),
        Input("date-range", "end_date"),
        Input("data-revision", "data"),
        Input("leverage-input", "value"),
        Input("margin-input", "value"),
        Input("night-dropdown", "value"),
        Input("day-dropdown", "value"),
        Input("cash-dropdown", "value"),
        Input("cost-input", "value"),
        Input("borrow-input", "value"),
        Input("tax-input", "value"),
        Input("vix-input", "value"),
    )
    def update_dashboard(
        symbol: str | None,
        start: str | None,
        end: str | None,
        _revision,
        leverage: float | None,
        margin_rate: float | None,
        night: str | None,
        day: str | None,
        cash_mode: str | None,
        cost_bps: float | None,
        borrow_rate: float | None,
        tax_rate: float | None,
        vix_max: float | None,
    ):
        with cache_lock:
            if not symbol or symbol not in data_cache:
                return _empty_figure("No data available"), html.Div()
            if not start or not end:
                return _empty_figure("Select date range"), html.Div()

            try:
                lev = 1.0 if leverage is None else leverage
                cost = DEFAULT_COST_BPS if cost_bps is None else cost_bps
                df = apply_assumptions(
                    data_cache[symbol],
                    market_cache.get("cash"),
                    market_cache.get("vix"),
                    leverage=lev,
                    margin_rate=DEFAULT_MARGIN_RATE if margin_rate is None else margin_rate,
                    short_overnight=(night == "short"),
                    short_intraday=(day == "short"),
                    use_cash=(cash_mode != "none"),
                    cost_bps=cost,
                    borrow_rate=DEFAULT_BORROW_RATE if borrow_rate is None else borrow_rate,
                    tax_rate=0.0 if tax_rate is None else tax_rate,
                    vix_max=None if not vix_max else vix_max,
                )
                filtered = apply_round_trip_cost(slice_range(df, start, end), cost, lev)
                if filtered.empty:
                    return _empty_figure("No data in range"), html.Div()
                short_overnight = night == "short"
                short_intraday = day == "short"
                return (
                    _performance_figure(
                        get_cumulative_series(filtered),
                        short_overnight=short_overnight,
                        short_intraday=short_intraday,
                    ),
                    _metrics_display(
                        calculate_metrics(filtered, start, end),
                        short_overnight=short_overnight,
                        short_intraday=short_intraday,
                    ),
                )
            except Exception as exc:
                log.exception("Dashboard update failed")
                return _empty_figure(f"Error: {exc}"), html.Div()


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


def _performance_figure(
    data: pd.DataFrame,
    short_overnight: bool = False,
    short_intraday: bool = False,
) -> go.Figure:
    fig = go.Figure()
    for key, name, dash in (
        ("overnight", ("Short " if short_overnight else "") + "Overnight", "solid"),
        ("intraday", ("Short " if short_intraday else "") + "Intraday", "solid"),
        ("buy_hold", "Buy & Hold", "dash"),
    ):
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


def _metrics_display(
    metrics: dict[str, dict[str, float]],
    short_overnight: bool = False,
    short_intraday: bool = False,
) -> html.Div:
    cards = (
        ("overnight", ("Short " if short_overnight else "") + "Overnight", "Close → Open", "metric-card-overnight"),
        ("intraday", ("Short " if short_intraday else "") + "Intraday", "Open → Close", "metric-card-intraday"),
        ("buy_hold", "Buy & Hold", "Close → Close", "metric-card-buyhold"),
    )
    return html.Div(
        className="metrics-grid",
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
