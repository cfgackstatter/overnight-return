# Overnight Return

Compare **overnight** (close → open), **intraday** (open → close), and **buy & hold** cumulative returns for Yahoo Finance tickers. Built with Dash.

The previous AWS Elastic Beanstalk demo is no longer deployed. Run locally, or use the Makefile if you want to host it on AWS again.

## Features

- Cumulative return chart for overnight, intraday, and buy & hold
- Period presets (YTD / 1Y / 3Y / 5Y / 10Y) plus custom date range
- Total return and annualized Sharpe (mean / vol × √252) per strategy
- Add, remove, and refresh tickers in the UI; names come from Yahoo Finance
- Data loaded at startup; Refresh re-downloads prices

## Requirements

- Python 3.10+
- `make` (optional but recommended)

## Quick start

```bash
git clone https://github.com/cfgackstatter/overnight-return.git
cd overnight-return
make run
```

Open [http://localhost:8080](http://localhost:8080).

Without Make:

```bash
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp tickers.example.txt tickers.txt
python3 application.py
```

Other local targets: `make serve` (gunicorn), `make update` (latest packages), `make check`, `make clean`.

## Tickers

`tickers.txt` is a local runtime file and is not tracked in git. Defaults live in `tickers.example.txt`:

```text
SPY
QQQ
DIA
IWM
```

`make install` copies the example file if `tickers.txt` is missing. Edit the file or use Add / Remove in the UI. One symbol per line; `#` starts a comment.

## Strategies

| Strategy   | Window              | Daily return                         |
|------------|---------------------|--------------------------------------|
| Overnight  | Close → next open   | `(Open_t − Close_{t−1}) / Close_{t−1}` |
| Intraday   | Open → close        | `(Close_t − Open_t) / Open_t`        |
| Buy & hold | Close → close       | `(Close_t − Close_{t−1}) / Close_{t−1}` |

Prices come from Yahoo Finance daily OHLC via [`yfinance`](https://github.com/ranaroussi/yfinance) (adjusted). History is requested from 1990 onward (subject to ticker availability).

## Project layout

```text
overnight-return/
├── application.py         # Dash entry point (WSGI: application)
├── layout.py              # UI and callbacks
├── data_utils.py          # Download, strategies, metrics
├── tickers.example.txt    # Default ticker list
├── assets/style.css
├── requirements.txt
├── Makefile
└── Procfile               # gunicorn command for Elastic Beanstalk
```

## Deploy (Elastic Beanstalk)

Requires the [EB CLI](https://docs.aws.amazon.com/elasticbeanstalk/latest/dg/eb-cli3.html) and AWS credentials.

```bash
make eb-init
make eb-create    # first time
make deploy       # subsequent updates
make eb-open
```

`application.py` exposes `application` for gunicorn. Use a single worker: price data is cached in process memory.
