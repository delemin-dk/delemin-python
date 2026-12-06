# delemin for Python

The official Python SDK for **deleminAPI** – official data on Danish companies from the public registers: every company in
the Danish company register (CVR), annual reports filed with Erhvervsstyrelsen (normalised over the years), owners and
management, share capital and capital changes, notices in Statstidende, properties, public contracts and grants.

- One typed method for every operation in [the OpenAPI document](https://delemin.com/api/v1/openapi.json), with
  `TypedDict` response types (`delemin.types`) – generated from the document.
- Sync and asyncio clients on [httpx](https://www.python-httpx.org).
- An API key or an OAuth 2.1 bearer token (»Log ind med delemin«).
- Retries on HTTP 429 and 503 that honour `Retry-After`; the credits each call cost and the key's remaining quota.

## Install

```bash
pip install delemin
```

Python 3.10 or later.

## Use

Create a key under **API-nøgler** at https://delemin.com/app/api and keep it out of your code (`DELEMIN_API_KEY`):

```python
from delemin import Delemin

with Delemin() as delemin:                       # or Delemin("dlm_…")
    company = delemin.get_company("24256790")
    print(company["data"]["name"])

    hits = delemin.search_companies("Novo Nordisk", limit=5)
    rows = delemin.screen_companies(municipalities="751", employees_min=100)   # Aarhus, 100+ employees

    # any operation by its operationId:
    owners = delemin.call("get_ownership", cvr="24256790")

    # what the call cost and what is left of the quota:
    data, info = delemin.call_with_response("get_financials", cvr="24256790")
    print(info.credits, info.remaining)
```

Asyncio:

```python
from delemin import AsyncDelemin

async with AsyncDelemin() as delemin:
    company = await delemin.get_company("24256790")
```

Response types for your editor and type checker:

```python
from delemin.types import GetCompanyResponse
```

### OAuth

In an app where your users sign in with delemin, pass their access token (scope `api`) – or a function that returns a
fresh one; it is called before every request (an `async` function for `AsyncDelemin`):

```python
delemin = Delemin(access_token=lambda: tokens.current(), user_agent="acme-crm/2.1")
```

The authorization server is described at https://delemin.com/.well-known/oauth-authorization-server (authorization code
with PKCE S256).

### Errors and retries

A failed call raises `DeleminError` with `status`, `code` (e.g. `not_found`, `quota_exceeded`, `invalid_argument`) and
the API's `message`. HTTP 429 and 503 are retried up to `max_retries` (default 3) after `Retry-After`; 502/504 and network
errors are retried for GET and DELETE only. A wait longer than `max_retry_delay` (default 60 s) is not attempted – the
error is raised instead. `ask` analyses can take minutes: pass `timeout=300` to the client for those.

### Prices

Calls on Pro and Team cost credits (2 for a look-up of one company, 5 for a search or a list, `ask` by use); free keys
count calls in their monthly quota instead. Prices: https://delemin.com/priser. Amounts are in DKK; gross profit is the
default top line, because most small Danish companies do not disclose revenue.

## Documentation

- Developer docs: https://delemin.com/developers/docs
- API reference and OpenAPI: https://delemin.com/developers/api · https://delemin.com/api/v1/openapi.json
- deleminMCP (for AI assistants): https://delemin.com/mcp
- Terms of the data: https://delemin.com/api-vilkaar

## Development

```bash
pip install -e ".[dev]"
python scripts/gen_sdk.py      # src/delemin/_models.py and _operations.py from the live OpenAPI document
ruff check . && pytest -q
```

Releases: raise `version` in pyproject.toml and src/delemin/_version.py on `main`; the release workflow publishes to PyPI
with trusted publishing (and attestations) once PyPI has a trusted publisher for this repository and the variable
`PYPI_PUBLISH` is `true`.

## Dansk

Det officielle Python-SDK til **deleminAPI** – officielle data om danske selskaber fra de offentlige registre (CVR,
årsrapporter, ejere og ledelse, kapital, Statstidende, ejendomme, offentlige kontrakter og tilskud). Installér med
`pip install delemin`, opret en nøgle under **API-nøgler** på https://delemin.com/app/api, og kald
`Delemin().get_company("24256790")`. Alle operationer har en typet metode; `call()` når dem alle ved deres operationId.
Dokumentation: https://delemin.com/developers/docs.

---

MIT licence. The SDK is open source; the data and the service are not – see https://delemin.com/api-vilkaar.
delemin is run by delemin.tech_ ApS.
