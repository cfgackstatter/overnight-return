PYTHON ?= python3
VENV   ?= venv
BIN    := $(VENV)/bin
PORT   ?= 8080
PIP    := $(BIN)/pip
PY     := $(BIN)/python
EB_PLATFORM ?= Python 3.14 running on 64bit Amazon Linux 2023

.PHONY: help venv install tickers run serve update check clean \
	eb-init eb-create deploy eb-deploy eb-open eb-status

help:
	@echo "Local:"
	@echo "  make install   Create venv, install deps, seed tickers.txt"
	@echo "  make run       Dev server at http://localhost:$(PORT)"
	@echo "  make serve     Production server (gunicorn)"
	@echo "  make update    Upgrade pinned packages to latest"
	@echo "  make check     Import app and smoke-test data helpers"
	@echo "  make clean     Remove venv and caches"
	@echo ""
	@echo "AWS Elastic Beanstalk (optional):"
	@echo "  make eb-init   eb init"
	@echo "  make eb-create Create environment on $(EB_PLATFORM)"
	@echo "  make deploy    Deploy current version"
	@echo "  make eb-open   Open deployed URL"
	@echo "  make eb-status Environment health"

$(BIN)/python:
	$(PYTHON) -m venv $(VENV)

venv: $(BIN)/python

install: venv tickers
	$(PIP) install -U pip
	$(PIP) install -r requirements.txt

tickers:
	@test -f tickers.txt || cp tickers.example.txt tickers.txt

run: tickers
	@test -x $(PY) || $(MAKE) install
	DASH_DEBUG=1 PORT=$(PORT) $(PY) application.py

serve: tickers
	@test -x $(BIN)/gunicorn || $(MAKE) install
	PORT=$(PORT) $(BIN)/gunicorn --bind 0.0.0.0:$(PORT) --workers 1 --threads 8 --timeout 120 application:application

update: venv
	$(PIP) install -U pip
	$(PIP) install -U dash plotly yfinance pandas numpy pyarrow gunicorn
	$(PY) -c "import importlib.metadata as m; pkgs=['dash','plotly','yfinance','pandas','numpy','pyarrow','gunicorn']; open('requirements.txt','w').write(''.join(f'{p}=={m.version(p)}\n' for p in pkgs))"
	@echo "Updated requirements.txt:"
	@cat requirements.txt

check: install
	$(PY) -c "from data_utils import load_tickers, calculate_daily_strategies; import pandas as pd; \
df=pd.DataFrame({'Date':pd.date_range('2024-01-01',periods=5),'Open':[1,1.1,1.2,1.1,1.3],'Close':[1.05,1.15,1.1,1.2,1.25]}); \
out=calculate_daily_strategies(df); assert len(out)==4; \
from data_utils import build_book; book=build_book(out, out, night_lev=1, day_lev=-1, use_cash=False, cost_bps=0, borrow_rate=0); assert abs(book['day_session'].iloc[0]+out['intraday_return'].iloc[0])<1e-12; \
print('tickers', load_tickers()); print('OK')"

clean:
	rm -rf $(VENV) __pycache__ .pytest_cache
	find . -name '*.pyc' -delete

eb-init:
	eb init

eb-create: install
	eb create overnight-return-env --platform "$(EB_PLATFORM)"

deploy eb-deploy:
	eb deploy

eb-open:
	eb open

eb-status:
	eb status
