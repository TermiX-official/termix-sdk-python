import httpx
import pytest

from termix_platform_sdk.realtime import (
    RealtimeResource,
    _parse_event,
)


def test_parse_complete_event():
    result = _parse_event(
        "event: update\nid: 123\ndata: hello"
    )
    assert result == {
        "event": "update",
        "id": "123",
        "data": "hello",
    }


def test_parse_multiline_data():
    result = _parse_event(
        "data: first\ndata: second"
    )
    assert result["data"] == "first\nsecond"


def test_parse_comment():
    assert _parse_event(": heartbeat") is None


def test_parse_empty():
    assert _parse_event("") is None


def test_parse_unknown_field():
    assert _parse_event("unknown: value") is None


def test_parse_without_space():
    result = _parse_event("data:hello")
    assert result["data"] == "hello"


@pytest.mark.asyncio
async def test_realtime_mock_event():
    events = []

    def handler(request):
        return httpx.Response(
            200,
            text="event: update\ndata: hello\n\n",
            headers={
                "content-type": "text/event-stream"
            },
        )

    transport = httpx.MockTransport(handler)

    async with httpx.AsyncClient(
        transport=transport
    ) as client:
        resource = RealtimeResource(
            "https://example.invalid",
            lambda: "dummy-token",
            client=client,
        )

        task = await resource.subscribe(events.append)
        await task

    assert len(events) == 1
    assert events[0]["data"] == "hello"


@pytest.mark.asyncio
async def test_realtime_ignores_comment_events():
    events = []

    def handler(request):
        return httpx.Response(
            200,
            text=": heartbeat\n\ndata: hello\n\n",
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    ) as client:
        resource = RealtimeResource(
            "https://example.invalid",
            lambda: "dummy-token",
            client=client,
        )
        task = await resource.subscribe(events.append)
        await task

    assert len(events) == 1
    assert events[0]["data"] == "hello"


@pytest.mark.asyncio
async def test_realtime_http_error_callback():
    errors = []
    events = []

    def handler(request):
        return httpx.Response(503)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    ) as client:
        resource = RealtimeResource(
            "https://example.invalid",
            lambda: "dummy-token",
            client=client,
        )
        task = await resource.subscribe(
            events.append, errors.append
        )
        await task

    assert events == []
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)
    assert "503" in str(errors[0])
