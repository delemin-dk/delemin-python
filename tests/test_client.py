"""The clients against httpx.MockTransport – no network, no key."""

import asyncio
import json
import pathlib
import re

import httpx
import pytest

from delemin import OPERATIONS, AsyncDelemin, Delemin, DeleminError, retry_after_seconds


def mock(*answers):
    calls = []
    queue = list(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        a = queue.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    return handler, calls


def ok(body, **headers):
    return httpx.Response(200, json=body, headers=headers)


def err(status, code, message="x", **headers):
    return httpx.Response(status, json={"error": {"code": code, "message": message}}, headers=headers)


def client(handler, **kw):
    return Delemin("dlm_test", http_client=httpx.Client(transport=httpx.MockTransport(handler)), max_retry_delay=5, **kw)


def test_path_query_and_key():
    h, calls = mock(ok({"data": {"cvr": "59388517", "name": "FOSS A/S"}}, **{"x-delemin-credits": "2", "x-ratelimit-remaining": "998"}))
    d = client(h)
    data = d.get_company("59388517")
    assert data["data"]["name"] == "FOSS A/S"
    assert str(calls[0].url) == "https://delemin.com/api/v1/companies/59388517"
    assert calls[0].headers["authorization"] == "Bearer dlm_test"
    assert calls[0].headers["user-agent"].startswith("delemin-python/")
    assert d.last_response.credits == 2 and d.last_response.remaining == 998

    h, calls = mock(ok({"data": {"results": []}}))
    client(h).search_companies("FOSS A/S", limit=5)
    assert calls[0].url.path == "/api/v1/companies"
    assert dict(calls[0].url.params) == {"q": "FOSS A/S", "limit": "5"}


def test_post_body_and_generic_call():
    h, calls = mock(ok({"data": {}}), ok({"data": {}}))
    d = client(h)
    d.ask("Hvor mange ApS er der i Vejle?", limit=3)
    assert calls[0].method == "POST"
    assert json.loads(calls[0].content) == {"question": "Hvor mange ApS er der i Vejle?", "limit": 3}
    _, info = d.call_with_response("get_financials", cvr="59388517")
    assert calls[1].url.path == "/api/v1/companies/59388517/financials" and info.status == 200


def test_access_token_function_is_asked_every_time():
    n = iter(range(1, 10))
    h, calls = mock(ok({}), ok({}))
    d = Delemin(access_token=lambda: f"tok{next(n)}", http_client=httpx.Client(transport=httpx.MockTransport(h)))
    d.get_company("59388517")
    d.get_company("59388517")
    assert [c.headers["authorization"] for c in calls] == ["Bearer tok1", "Bearer tok2"]


def test_retries_429_with_retry_after():
    h, calls = mock(err(429, "rate_limited", **{"retry-after": "0"}), ok({"data": {"ok": 1}}))
    assert client(h).get_company("59388517") == {"data": {"ok": 1}}
    assert len(calls) == 2


def test_gives_up_and_raises_the_api_error():
    h, calls = mock(*[err(429, "quota_exceeded", "Monthly quota used", **{"retry-after": "0"})] * 3)
    with pytest.raises(DeleminError) as e:
        client(h, max_retries=2).get_company("59388517")
    assert e.value.status == 429 and e.value.code == "quota_exceeded" and len(calls) == 3


def test_never_waits_longer_than_max_retry_delay():
    h, calls = mock(err(429, "rate_limited", **{"retry-after": "3600"}))
    with pytest.raises(DeleminError):
        client(h).get_company("59388517")
    assert len(calls) == 1


def test_404_not_retried_network_error_on_get_is(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    h, calls = mock(err(404, "not_found"))
    with pytest.raises(DeleminError, match="not_found"):
        client(h).get_company("12345678")
    assert len(calls) == 1
    h, calls = mock(httpx.ConnectError("boom"), ok({"ok": True}))
    assert client(h).get_company("59388517") == {"ok": True}


def test_refused_before_any_request(monkeypatch):
    h, calls = mock()
    with pytest.raises(DeleminError, match="cvr is required"):
        client(h).call("get_company")
    with pytest.raises(DeleminError, match="Unknown operation"):
        client(h).call("get_compnay", cvr="1")
    monkeypatch.delenv("DELEMIN_API_KEY", raising=False)
    with pytest.raises(DeleminError, match="missing_key"):
        Delemin()
    assert calls == []


def test_async_client():
    async def run():
        h, calls = mock(err(503, "upstream_error", **{"retry-after": "0"}), ok({"data": {"name": "X"}}))

        async def token():
            return "async-tok"

        async with AsyncDelemin(access_token=token, http_client=httpx.AsyncClient(transport=httpx.MockTransport(h))) as d:
            r = await d.get_company("59388517")
        assert r["data"]["name"] == "X" and calls[1].headers["authorization"] == "Bearer async-tok"

    asyncio.run(run())


def test_retry_after_formats():
    assert retry_after_seconds("2") == 2
    assert retry_after_seconds("Thu, 01 Jan 1970 00:00:10 GMT", now=4) == 6
    assert retry_after_seconds(None) is None


def test_every_operation_has_a_method():
    for oid in OPERATIONS:
        assert callable(getattr(Delemin, oid)), oid
        assert asyncio.iscoroutinefunction(getattr(AsyncDelemin, oid)), oid


def test_nothing_public_carries_the_old_name_or_an_em_dash():
    root = pathlib.Path(__file__).resolve().parent.parent
    for p in [root / "README.md", root / "pyproject.toml", *(root / "src").rglob("*.py")]:
        t = p.read_text("utf-8")
        assert not re.search(r"valoer|valør|vlr_|lovable\.app", t, re.I), p
        assert "\u2014" not in t, p


def test_an_answer_to_ask_may_take_minutes():
    assert Delemin("k")._timeout_of("ask") == 300 and Delemin("k", timeout=600)._timeout_of("ask") == 600
    assert Delemin("k")._timeout_of("get_company") is None  # as long as the client was told to
    assert client(lambda r: ok({}))._timeout_of("ask") is None  # a client of one's own keeps its own


def test_the_version_told_is_the_packages_own():
    from delemin import __version__

    assert f'version = "{__version__}"' in (pathlib.Path(__file__).parent.parent / "pyproject.toml").read_text("utf-8")
