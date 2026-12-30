import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from requests.exceptions import HTTPError

from core.config.config_field import create_field_from_schema
from core.plugin.builtin_plugins.search import main, utils
from core.plugin.builtin_plugins.search.anysearch import AnySearchClient
from core.plugin.builtin_plugins.search.utils import ApiKeyPool


def test_search_key_fields_are_masked_lists():
    path = Path(main.__file__).with_name("schema.json")
    source = json.loads(path.read_text(encoding="utf-8"))["section_source"]
    fields = create_field_from_schema("section_source", source).to_dict()["fields"]
    for name in ("tavily_key", "anysearch_key"):
        assert fields[name]["type"] == "list"
        assert fields[name]["default"] == []
        assert fields[name]["sensitive"] is True


@pytest.mark.parametrize("value", [None, "", [], [" ", None, 123]])
def test_empty_keys_disable_pool(value):
    assert not ApiKeyPool(value)


def test_legacy_single_key():
    keys = ApiKeyPool(" single ")
    assert list(keys.available()) == ["single"]
    assert list(keys.available()) == ["single"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("common", "seconds"),
    [
        ({}, 300),
        ({"key_cooldown_minutes": 2}, 120),
        ({"key_cooldown_minutes": 0}, 300),
        ({"key_cooldown_minutes": None}, 300),
    ],
)
async def test_independent_failover_across_hybrid_batch_and_extract(
    monkeypatch, tmp_path, common, seconds
):
    now = 100
    monkeypatch.setattr(utils, "monotonic", lambda: now)
    tavily = Mock()
    tavily.return_value.search.side_effect = [
        main.InvalidAPIKeyError("invalid"),
        {"results": []},
        {"results": []},
        {"results": []},
    ]
    tavily.return_value.extract.return_value = {"results": [{"raw_content": "text"}]}
    monkeypatch.setattr(main, "TavilyClient", tavily)
    headers = []

    async def handler(request):
        headers.append(request.headers["Authorization"])
        if len(headers) == 1:
            return httpx.Response(429, json={"code": -1, "message": "limited"})
        return httpx.Response(200, json={"code": 0, "data": {"results": []}})

    ctx = SimpleNamespace(
        get_plugin_data_dir=lambda: tmp_path, get_timezone=lambda: None
    )
    plugin = main.SearchPlugin(
        ctx,
        {
            "section_common": common,
            "section_source": {
                "tavily_key": [" t1 ", "", "t2"],
                "anysearch_key": ["a1", " a2 ", " ", "a3"],
            },
        },
    )
    await plugin.initialize()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:

        async def get_client():
            return client

        monkeypatch.setattr(plugin._any_client, "_get_http_client", get_client)
        await plugin.search(None, "first")
        await plugin.anysearch_batch_search(None, '[{"query":"one"},{"query":"two"}]')
        await plugin.extract_webpage(None, "https://example.com")
        now += seconds - 1
        await plugin.search(None, "last")
        now += 1
        await plugin.search(None, "recovered")
    await plugin.terminate()
    assert [call.args[0] for call in tavily.call_args_list] == [
        "t1",
        "t2",
        "t2",
        "t2",
        "t1",
    ]
    assert headers == ["Bearer a1", *["Bearer a2"] * 4, "Bearer a1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 402, 403, 429, 432, 433])
async def test_tavily_http_error_retries_without_cooldown(
    monkeypatch, tmp_path, status
):
    tavily = Mock()
    tavily.return_value.extract.side_effect = [
        HTTPError("temporary", response=SimpleNamespace(status_code=status)),
        {"results": [{"raw_content": "text"}]},
        main.UsageLimitExceededError("no quota"),
        main.ForbiddenError("denied"),
    ]
    monkeypatch.setattr(main, "TavilyClient", tavily)
    ctx = SimpleNamespace(get_plugin_data_dir=lambda: tmp_path)
    plugin = main.SearchPlugin(
        ctx,
        {
            "section_source": {
                "search_provider": "tavily",
                "tavily_key": ["first", "first", "second"],
            }
        },
    )
    await plugin.initialize()
    assert "text" in await plugin.extract_webpage(None, "https://example.com")
    assert "denied" in await plugin.extract_webpage(None, "https://example.com")
    assert "冷却" in await plugin.search(None, "cooling")
    assert [call.args[0] for call in tavily.call_args_list] == ["first", "second"] * 2
    await plugin.terminate()


@pytest.mark.asyncio
async def test_anysearch_transient_error_then_all_cooling():
    headers = []

    async def handler(request):
        headers.append(request.headers["Authorization"])
        if len(headers) == 1:
            raise httpx.ReadTimeout("timeout")
        if len(headers) == 2:
            return httpx.Response(200, json={"code": 0, "data": {"results": []}})
        if len(headers) == 3:
            return httpx.Response(
                402,
                json={
                    "code": -1,
                    "error_code": "daily_free_quota_exhausted",
                    "message": "quota exceeded",
                },
            )
        return httpx.Response(401, json={"code": 401, "message": "api_key=anonymous."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = AnySearchClient(
            "https://anysearch.test", api_key=["first", "second"], http_client=http
        )
        assert (await client.search("first"))["error"] is None
        assert "api_key=anonymous" in (await client.search("next"))["error"]
        assert "冷却" in (await client.extract("https://example.com"))["error"]
        assert headers == ["Bearer first", "Bearer second"] * 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code", "expected_key"),
    [
        (401, -1, "second"),
        (402, -1, "second"),
        (403, -1, "second"),
        (429, -1, "second"),
        (200, 402, "first"),
        (400, -1, "first"),
        (415, -1, "first"),
        (422, -1, "first"),
        (502, 429, "first"),
    ],
)
async def test_anysearch_cooldown_uses_only_http_status(status, code, expected_key):
    headers = []

    async def handler(request):
        headers.append(request.headers["Authorization"])
        if len(headers) == 1:
            return httpx.Response(
                status, json={"code": code, "message": "quota exceeded"}
            )
        return httpx.Response(200, json={"code": 0, "data": {"results": []}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = AnySearchClient(
            "https://anysearch.test", api_key=["first", "second"], http_client=http
        )
        assert (await client.search("failed attempt"))["error"] is None
        assert (await client.search("next request"))["error"] is None
        assert headers == ["Bearer first", "Bearer second", f"Bearer {expected_key}"]
