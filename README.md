# Overnight Return

See whether returns came overnight (close → open), during the trading day (open → close), or from simply holding the position.

Pick a ticker, choose a period, and compare the three paths on one chart. Each tile shows annualized return, total return, and Sharpe ratio.

## Features

- Overnight, intraday, and buy & hold on the same chart
- YTD, 1Y, 3Y, 5Y, 10Y, or a custom date range
- Add, remove, and refresh tickers in the app
- Optional leverage, shorting, cash sleeve, costs, tax, and VIX skip
- Works with any Yahoo Finance symbol

## Requirements

- Python 3.10+
- `make` (optional)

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
python3 application.py
```

## Tickers

The app starts with SPY, QQQ, DIA, and IWM. Add or remove symbols in the UI, or edit `tickers.txt` (one symbol per line).

## Strategies

| Strategy   | What it measures      |
|------------|-----------------------|
| Overnight  | Close → next open     |
| Intraday   | Open → close          |
| Buy & hold | Close → close         |

Prices are daily adjusted OHLC from Yahoo Finance.

Defaults are long overnight and long day, 1x, idle cash in SGOV (BIL before 2020), and 1 bp cost per side. Night and Day can be long or short independently. Hover a control label for the assumption. Shorting adds a borrow fee. Margin interest is charged only on overnight loans.

## Deploy

Optional. Requires the [EB CLI](https://docs.aws.amazon.com/elasticbeanstalk/latest/dg/eb-cli3.html) and AWS credentials.

```bash
make eb-init
make eb-create
make deploy
make eb-open
```
