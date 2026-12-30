"""Exercise missing-build recovery without starting the KiraAI lifecycle."""

import json
from html.parser import HTMLParser
from pathlib import Path
from string import Template
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from webui.routes.auth import AuthRoutes


class _LocaleElementParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._lang = None
        self.texts = {"en": [], "zh": []}

    def handle_starttag(self, tag, attrs):
        lang = dict(attrs).get("data-language")
        if lang in self.texts:
            self._lang = lang

    def handle_endtag(self, tag):
        self._lang = None

    def handle_data(self, data):
        if self._lang and data.strip():
            self.texts[self._lang].append(data.strip())


def _locale_texts(html: str) -> dict[str, list[str]]:
    parser = _LocaleElementParser()
    parser.feed(html)
    return parser.texts


@pytest.fixture
def recovery_client(tmp_path):
    app = FastAPI()
    dist = tmp_path / "dist"
    routes = AuthRoutes(app, SimpleNamespace(kira_config={}), "test-token", dist)
    routes.register()
    routes.register_spa_fallback()
    with TestClient(app) as client:
        yield client, dist


@pytest.mark.parametrize("path", ["/", "/login", "/overview"])
def test_missing_dist_returns_uncached_recovery_page(recovery_client, path):
    client, _ = recovery_client
    response = client.get(path, headers={"Accept": "text/html"})
    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/html")
    assert "no-store" in response.headers["cache-control"]
    texts = _locale_texts(response.text)
    assert texts["zh"] and texts["en"]
    assert '<script src=' not in response.text
    assert '<link ' not in response.text


@pytest.mark.parametrize("path", ["/api/missing", "/assets/missing.js", "/monacoeditorwork/missing.js", "/page/missing"])
def test_recovery_does_not_replace_api_or_asset_errors(recovery_client, path):
    client, _ = recovery_client
    response = client.get(path, headers={"Accept": "text/html"})
    assert response.status_code == 404
    texts = _locale_texts(response.text)
    assert not texts["zh"] and not texts["en"]


@pytest.mark.parametrize("path", ["/", "/login", "/overview"])
def test_restored_index_is_served_on_next_request(recovery_client, path):
    client, dist = recovery_client
    assert client.get(path, headers={"Accept": "text/html"}).status_code == 503
    dist.mkdir()
    (dist / "index.html").write_text("<html>restored</html>", encoding="utf-8")
    response = client.get(path, headers={"Accept": "text/html"})
    assert response.status_code == 200
    assert response.text == "<html>restored</html>"
    assert "no-store" in response.headers["cache-control"]


def test_non_browser_requests_and_health_remain_unchanged(recovery_client):
    client, _ = recovery_client
    assert client.get("/").status_code == 404
    assert client.get("/overview").status_code == 404
    assert client.post("/overview", headers={"Accept": "text/html"}).status_code == 404
    assert client.get("/api/health").json()["status"] == "ok"


def test_recovery_locales_match_template():
    webui = Path(__file__).resolve().parents[2] / "webui"
    messages = {
        locale: json.loads((webui / "locales" / f"frontend_unavailable.{locale}.json").read_text(encoding="utf-8"))
        for locale in ("en", "zh")
    }
    assert messages["en"].keys() == messages["zh"].keys()
    template = (webui / "templates" / "frontend_unavailable.html").read_text(encoding="utf-8")
    identifiers = {
        match.group("named") or match.group("braced")
        for match in Template.pattern.finditer(template)
    }
    assert identifiers == set(messages["en"]) | {"page_title", "release_url"}
    for translations in messages.values():
        assert all(isinstance(value, str) and value.strip() for value in translations.values())
