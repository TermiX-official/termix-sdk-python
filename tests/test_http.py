import asyncio
import httpx
import pytest

from termix_platform_sdk.auth import AuthResource, TokenStore
from termix_platform_sdk.errors import ConflictError, NotFoundError, ValidationError
from termix_platform_sdk.http import HttpClient

BASE = "http://test.local/api/v1"


def make(routes):
    counts = {}

    def handler(request: httpx.Request) -> httpx.Response:
        key = f"{request.method} {request.url.path}"
        counts[key] = counts.get(key, 0) + 1
        status, body = routes[key](counts[key])
        return httpx.Response(status) if body is None else httpx.Response(status, json=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return client, counts


@pytest.mark.asyncio
async def test_error_mapping():
    client, _ = make({
        "GET /api/v1/x": lambda n: (404, {"error": {"code": "NOT_FOUND", "message": "no"}}),
        "GET /api/v1/y": lambda n: (400, {"error": {"code": "BAD", "message": "bad"}}),
        "POST /api/v1/z": lambda n: (409, {"error": {"code": "CONFLICT", "message": "c"}}),
    })
    http = HttpClient(BASE, max_retries=0, client=client)
    with pytest.raises(NotFoundError):
        await http.get("/x")
    with pytest.raises(ValidationError):
        await http.get("/y")
    with pytest.raises(ConflictError):
        await http.post("/z")


@pytest.mark.asyncio
async def test_retry_get_on_500():
    client, counts = make({
        "GET /api/v1/flaky": lambda n: (500, {"error": {"code": "X", "message": "x"}}) if n < 3 else (200, {"ok": True}),
    })
    http = HttpClient(BASE, max_retries=3, client=client)
    res = await http.get("/flaky")
    assert res["ok"] is True
    assert counts["GET /api/v1/flaky"] == 3


@pytest.mark.asyncio
async def test_no_retry_post_on_500():
    client, counts = make({
        "POST /api/v1/write": lambda n: (500, {"error": {"code": "X", "message": "x"}}),
    })
    http = HttpClient(BASE, max_retries=3, client=client)
    with pytest.raises(Exception):
        await http.post("/write")
    assert counts["POST /api/v1/write"] == 1


@pytest.mark.asyncio
async def test_delete_targets_path():
    client, counts = make({"DELETE /api/v1/saved-listings/abc": lambda n: (204, None)})
    http = HttpClient(BASE, client=client)
    await http.delete("/saved-listings/abc")
    assert counts["DELETE /api/v1/saved-listings/abc"] == 1


@pytest.mark.asyncio
async def test_401_refresh_then_retry():
    store = TokenStore(None, "refresh-token")
    client, counts = make({
        "POST /api/v1/auth/refresh": lambda n: (200, {"token": "new-access"}),
        "GET /api/v1/secure": lambda n: (401, {"error": {"code": "U", "message": "no"}}) if n < 2 else (200, {"ok": True}),
    })
    http = HttpClient(BASE, token_provider=lambda: store.access, client=client)
    auth = AuthResource(http, store)
    http.on_unauthorized = auth.try_refresh
    res = await http.get("/secure")
    assert res["ok"] is True
    assert store.access == "new-access"
    assert counts["GET /api/v1/secure"] == 2


@pytest.mark.asyncio
async def test_concurrent_401_coalesces_into_single_refresh():
    store = TokenStore("expired-access", "refresh-1")
    counts = {"refresh": 0, "secure": 0}
    refresh_started = asyncio.Event()
    release_refresh = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/refresh":
            counts["refresh"] += 1
            refresh_started.set()
            await release_refresh.wait()
            return httpx.Response(200, json={"token": "fresh-access", "refreshToken": "refresh-2"})
        counts["secure"] += 1
        if request.headers.get("authorization") != "Bearer fresh-access":
            return httpx.Response(401, json={"error": {"code": "UNAUTH", "message": "expired"}})
        return httpx.Response(200, json={"ok": True, "path": request.url.path})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    http = HttpClient(BASE, max_retries=0, token_provider=lambda: store.access, client=client)
    auth = AuthResource(http, store)
    http.on_unauthorized = auth.try_refresh

    async def run_all():
        return await asyncio.gather(
            http.get("/secure/1"),
            http.get("/secure/2"),
            http.get("/secure/3"),
        )

    task = asyncio.create_task(run_all())
    await refresh_started.wait()
    await asyncio.sleep(0.02)
    release_refresh.set()
    results = await task

    assert len(results) == 3
    assert all(r["ok"] for r in results)
    assert counts["refresh"] == 1
    assert store.access == "fresh-access"
    assert store.refresh == "refresh-2"


@pytest.mark.asyncio
async def test_staggered_401_reuses_already_rotated_token():
    store = TokenStore("expired-access", "refresh-1")
    counts = {"refresh": 0}
    slow_401_gate = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/refresh":
            counts["refresh"] += 1
            return httpx.Response(200, json={"token": "fresh-access", "refreshToken": "refresh-2"})
        if request.headers.get("authorization") != "Bearer fresh-access":
            if request.url.path == "/api/v1/slow":
                await slow_401_gate.wait()
            return httpx.Response(401, json={"error": {"code": "UNAUTH", "message": "expired"}})
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    http = HttpClient(BASE, max_retries=0, token_provider=lambda: store.access, client=client)
    auth = AuthResource(http, store)
    http.on_unauthorized = auth.try_refresh

    slow_task = asyncio.create_task(http.get("/slow"))
    await asyncio.sleep(0.01)  # slow request is in flight with expired-access
    fast_res = await http.get("/fast")  # triggers refresh -> store.access becomes fresh-access
    slow_401_gate.set()  # slow request now receives 401 after refresh already completed
    slow_res = await slow_task

    assert fast_res["ok"] is True
    assert slow_res["ok"] is True
    assert counts["refresh"] == 1


@pytest.mark.asyncio
async def test_post_with_idempotency_key_retries_on_500():
    seen_keys = []
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        seen_keys.append(request.headers.get("idempotency-key"))
        if calls["n"] < 3:
            return httpx.Response(500, json={"error": {"code": "ERR", "message": "transient"}})
        return httpx.Response(200, json={"id": "sess-1"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    http = HttpClient(BASE, max_retries=3, client=client)
    res = await http.post("/checkout/sessions", body={"offerId": "o1"}, idempotency_key="checkout-o1-1")
    assert res["id"] == "sess-1"
    assert calls["n"] == 3
    assert seen_keys == ["checkout-o1-1"] * 3


@pytest.mark.asyncio
async def test_post_with_idempotency_key_respects_explicit_idempotent_false():
    client, counts = make({
        "POST /api/v1/checkout/sessions": lambda n: (500, {"error": {"code": "ERR", "message": "fail"}}),
    })
    http = HttpClient(BASE, max_retries=3, client=client)
    with pytest.raises(Exception):
        await http.post("/checkout/sessions", body={"offerId": "o1"}, idempotency_key="k1", idempotent=False)
    assert counts["POST /api/v1/checkout/sessions"] == 1


@pytest.mark.asyncio
async def test_logout_during_refresh_does_not_resurrect_tokens():
    store = TokenStore("expired-access", "refresh-1")
    refresh_started = asyncio.Event()
    release_refresh = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/refresh":
            refresh_started.set()
            await release_refresh.wait()
            return httpx.Response(200, json={"token": "resurrected", "refreshToken": "refresh-2"})
        return httpx.Response(204)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    http = HttpClient(BASE, max_retries=0, token_provider=lambda: store.access, client=client)
    auth = AuthResource(http, store)

    refresh_task = asyncio.create_task(auth.try_refresh())
    await refresh_started.wait()
    await auth.logout()
    release_refresh.set()
    ok = await refresh_task

    assert ok is False
    assert store.access is None
    assert store.refresh is None
