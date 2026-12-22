import pytest

from termix_platform_sdk import collect, paginate


@pytest.mark.parametrize("limit", [0, -1])
async def test_nonpositive_limit_leaves_iterator_untouched(limit):
    calls = []

    async def fetch(page):
        calls.append(page)
        return {"items": [1, 2], "totalPages": 1}

    rows = paginate(fetch)
    assert await collect(rows, limit=limit) == []
    assert calls == []
    assert await collect(rows, limit=1) == [1]
    assert calls == [1]
