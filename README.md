# wikifolio-api
A Python API-Wrapper for the unofficial wikifolio API

## Usage
- Clone this repo
- Install dependecies with `pip install -r requirements.txt`
- Create a new file inside it with the following content (the wikifolio-ID is the name of your wikifolio, e.g. "wf000igb03")
- **Very important suggestion for everbody using this package!** Don't overdo the API calls. The wikifolio team is not stupid, make pauses/delays between EVERY api action, for example a few seconds. Otherwise it is likely that your IP or account gets blocked. Don't abuse this package to "make a full copy" of the wikifolios on your machine. **Only use what you really need!**

```python
from wikifolio import Wikifolio

wf = Wikifolio("email", "password", "wikifolioID")
print(wf.performance_ever)
```

### Built-in request throttling (optional)

The warning above is the reason this option exists. Instead of sleeping in your
own code, let the client space out every request for you:

```python
from wikifolio import Wikifolio

# recommended: a random 2-5 second gap between every request
with Wikifolio("email", "password", "wikifolioID", request_delay=(2.0, 5.0)) as wf:
    print(wf.performance_ever)

# a fixed gap, or none at all (the default, identical to older versions)
wf = Wikifolio("email", "password", "wikifolioID", request_delay=5)
wf = Wikifolio("email", "password", "wikifolioID")            # request_delay=None
```

- The gap is drawn uniformly from the given range and measured from the end of
  the previous response, so requests never overlap.
- The first request (login) is not delayed.
- Optional extras: `request_burst=(calls, seconds)` caps bursts, and
  `request_retries=n` retries **idempotent** requests only (never an order
  placement, which could duplicate a fill).
- Call `wf.close()` (or use `with`) to stop the background worker;
  `wf.request_stats` reports how many requests ran and how long they waited.

## Current state of functionality
- tested on a wikifolio which is (not yet) investible [19.02.2023], all things except buy_quote/sell_quote succesfully tested. For my purpose limit (and stop-limit) orders are sufficient.
- tested on a wikifolio which is investible [03.08.2023]: Wikifolio has changed some structured data. Fixed things (hopefully all), tested some. _I need to write some tests to be sure that everything works as expected if this happens more often._

## Features
- Perfomance Indicators (`wf.performance_since_emission`, `wf.performance_ever`, ...)
- Properties (see [#2](https://github.com/henrydatei/wikifolio-api/issues/2))
- Buy and Sell orders (limit order and quote order)

## Requirements and tests

What the package must do is written down in [REQUIREMENTS.md](REQUIREMENTS.md),
with a stable requirement ID (`WFA-REQ-nnn`) per behaviour and a traceability
table to the test that proves it.

```bash
pip install -r requirements-dev.txt
python -m pytest
```

`requirements-dev.txt` is test tooling only (`pytest`); the runtime requirements
are unchanged in `requirements.txt`. The suite runs offline: the HTTP layer is a
fake response and the structured data is a hand-built `__NEXT_DATA__` payload.

## TODOs
- 2FA (implemented, but needs testing). Somebody with an approved wikifolio account should test and report if and how 2FA works (as reported in the issues, real investing/trading requires 2FA)
- provide some Jupyter notebooks to demonstrate proper use of the key features (or any other form of documentation)
