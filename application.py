"""Main entry point for Dash Day vs Night Returns app.

Named application.py for AWS Elastic Beanstalk; WSGI target is `application`.
"""

from __future__ import annotations

import logging
import os

from dash import Dash

from data_utils import load_all_data, load_market_data, load_names, load_tickers
from layout import create_layout

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

app = Dash(
    __name__,
    suppress_callback_exceptions=True,
    meta_tags=[{"name": "viewport", "content": "width=device-width, initial-scale=1.0"}],
)
app.title = "Day vs Night Returns"

log.info("Loading historical data...")
data_cache = load_all_data(load_tickers())
name_cache = load_names(list(data_cache))
market_cache = load_market_data()
log.info("Data loading complete (%s tickers)", len(data_cache))

app.layout = create_layout(app, data_cache, name_cache, market_cache)
application = app.server

if __name__ == "__main__":
    debug = os.getenv("DASH_DEBUG", "").lower() in {"1", "true", "yes"}
    port = int(os.getenv("PORT", "8080"))
    app.run(host="0.0.0.0", port=port, debug=debug)
