import pytest

from termix_platform_sdk.config import (
    CHAINS,
    DEFAULT_CHAIN,
    resolve_base_url,
)


def test_default_chain():
    assert DEFAULT_CHAIN == "bsc"


@pytest.mark.parametrize("chain", list(CHAINS))
def test_configured_chain_url(chain):
    assert resolve_base_url(chain=chain) == (
        CHAINS[chain].host + "/api/v1"
    )


@pytest.mark.parametrize("url", [
    "https://example.invalid",
    "https://example.invalid/",
    "https://example.invalid/api/v1",
    "https://example.invalid/api/v1/",
])
def test_base_url_normalization(url):
    assert resolve_base_url(base_url=url) == (
        "https://example.invalid/api/v1"
    )
