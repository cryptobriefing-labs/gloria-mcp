"""Categories that no longer exist get a clear answer, and an old recap is never served as current."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from gloria_mcp import server
from gloria_mcp.client import GloriaClient, InvalidInputError

LIVE = [{"code": c, "name": c.title(), "recap_timeframe": "12h"} for c in ("ai", "crypto", "predictions:tech", "tech")]


class Hub:
    """A fake ai-hub: the category list, one news item and one recap."""

    def __init__(self, categories=LIVE, categories_status=200, recap_age=timedelta(hours=1)):
        self.categories = categories
        self.categories_status = categories_status
        self.recap_age = recap_age
        self.paths = []

    def __call__(self, request):
        path = request.url.path
        self.paths.append(path)
        if path == "/available-feed-categories":
            return httpx.Response(self.categories_status, json=self.categories)
        if path == "/recaps":
            created = (datetime.now(timezone.utc) - self.recap_age).isoformat().replace("+00:00", "Z")
            return httpx.Response(200, json={"feed_category": "x", "timeframe": "12h", "recap": "text", "created_at": created})
        return httpx.Response(200, json=[{"id": "1", "signal": "headline"}])


@pytest.fixture
def install(monkeypatch):
    def _install(hub):
        client = GloriaClient("https://upstream.invalid", "t", transport=httpx.MockTransport(hub))
        monkeypatch.setattr(server, "_client", client)
        return hub

    return _install


def call(fn, **kwargs):
    return asyncio.run(fn(**kwargs))


@pytest.mark.parametrize("tool", [server.get_latest_news, server.get_news_recap])
def test_a_category_that_does_not_exist_is_named_and_never_requested(install, tool):
    hub = install(Hub())
    with pytest.raises(Exception, match="Not a current category: 'macro'. Current categories: ai, crypto, tech.") as info:
        call(tool, category="Macro")
    assert "search_news" in str(info.value) and "predictions" not in str(info.value)
    assert hub.paths == ["/available-feed-categories"]


def test_a_mixed_list_still_works(install):
    hub = install(Hub())
    assert call(server.get_latest_news, category="bitcoin,crypto") == [{"id": "1", "signal": "headline"}]
    assert hub.paths[-1] == "/news"


def test_no_category_needs_no_check(install):
    hub = install(Hub())
    call(server.get_latest_news)
    assert hub.paths == ["/news"]


def test_the_category_list_is_reused():
    hub = Hub()

    async def twice():
        client = GloriaClient("https://upstream.invalid", "t", transport=httpx.MockTransport(hub))
        await client.check_categories("crypto")
        with pytest.raises(InvalidInputError):
            await client.check_categories("bitcoin,rwa")

    asyncio.run(twice())
    assert hub.paths == ["/available-feed-categories"]


@pytest.mark.parametrize("hub", [Hub(categories_status=500), Hub(categories=[])])
def test_an_unreadable_category_list_blocks_nothing(install, hub):
    install(hub)
    assert call(server.get_latest_news, category="crypto")


def test_an_old_recap_is_not_served_as_current(install):
    install(Hub(recap_age=timedelta(days=33)))
    answer = call(server.get_news_recap, category="crypto")
    day = (datetime.now(timezone.utc) - timedelta(days=33)).date().isoformat()
    assert answer == {"error": f"No current recap for that category. The last one is from {day}."}


def test_a_fresh_recap_is_served(install):
    install(Hub(recap_age=timedelta(hours=30)))
    assert call(server.get_news_recap, category="crypto")["recap"] == "text"


def test_nothing_the_server_says_names_a_retired_category():
    async def texts():
        tools = await server.mcp.list_tools()
        return " ".join([server.mcp.instructions, await server.about(), *(t.description for t in tools),
                         json.dumps(await server.get_enriched_news())]).lower()

    said = asyncio.run(texts())
    for word in ("bitcoin", "ethereum", "solana", "defi", "macro", "rwa", "ripple", "perps", "hyperliquid", "18 "):
        assert word not in said, word
