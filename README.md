# Overnight Return

See whether returns came overnight (close → open), during the trading day (open → close), or from simply holding the position.

Pick a night asset and a day asset, set signed leverage (negative is short), and compare the combined book to an optional buy-and-hold benchmark. Each tile shows annualized return, total return, and Sharpe ratio.

## Features

- Independent overnight and day assets with signed leverage
- Combined book, overnight sleeve, day sleeve, and optional buy & hold benchmark
- YTD, 1Y, 3Y, 5Y, 10Y, or a custom date range
- Add, remove, and refresh tickers in the app
- Optional cash sleeve, costs, tax, and VIX skip
- Sharpe optimizer over tickers and leverage −2…2 in 0.1x steps (0 = cash)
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
| Combined   | Night session + day session |
| Overnight  | Close → next open     |
| Day        | Open → close          |
| Benchmark  | Buy & hold of a chosen ticker |

Prices are daily adjusted OHLC from Yahoo Finance.

Defaults are long 1x overnight and day, idle cash in SGOV (BIL before 2020), 1 bp cost per side, and SPY buy & hold as the benchmark. Pick Cash on a session to park in that sleeve with no trade costs. Hover a control label for the assumption. Negative leverage is short and adds a borrow fee. Margin interest is charged only on overnight loans.

## Deploy

Optional. Requires the [EB CLI](https://docs.aws.amazon.com/elasticbeanstalk/latest/dg/eb-cli3.html) and AWS credentials.

```bash
make eb-init
make eb-create
make deploy
make eb-open
```
