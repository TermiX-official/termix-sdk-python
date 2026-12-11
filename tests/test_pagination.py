import pytest

from termix_platform_sdk.pagination import collect, paginate


@pytest.mark.asyncio
async def test_multiple_pages():
    pages = {
        1: {"items": [1, 2], "totalPages": 2},
        2: {"items": [3], "totalPages": 2},
    }

    async def fetch(page):
        return pages[page]

    result = await collect(paginate(fetch))
    assert result == [1, 2, 3]


@pytest.mark.asyncio
async def test_empty_page():
    async def fetch(page):
        return {"items": [], "totalPages": 1}

    assert await collect(paginate(fetch)) == []


@pytest.mark.asyncio
async def test_missing_total_pages():
    async def fetch(page):
        return {"items": [1, 2]}

    assert await collect(paginate(fetch)) == [1, 2]


@pytest.mark.asyncio
async def test_collect_limit():
    async def generate():
        for i in range(10):
            yield i

    assert await collect(generate(), limit=3) == [0, 1, 2]


@pytest.mark.asyncio
async def test_collect_empty():
    async def generate():
        for item in []:
            yield item

    assert await collect(generate()) == []
