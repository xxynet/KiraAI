from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.utils.github import GitHubError
from core.utils.github_discussions import GitHubDiscussions


@pytest.fixture
def discussions():
    service = GitHubDiscussions(AsyncMock())
    service.graphql = AsyncMock()
    return service


@pytest.mark.asyncio
async def test_lookup_uses_exact_plugin_title_and_all_category_pages(discussions):
    target = {
        "id": "discussion",
        "title": "[Plugin Comments] plugin",
        "url": "https://github.com",
    }
    discussions.graphql.side_effect = [
        {
            "repository": {
                "discussions": {
                    "nodes": [{"title": "[Plugin Comments] plugin-other"}],
                    "pageInfo": {"hasNextPage": True, "endCursor": "next"},
                }
            }
        },
        {
            "repository": {
                "discussions": {"nodes": [target], "pageInfo": {"hasNextPage": False}}
            }
        },
    ]
    assert await discussions.discussion("plugin") == target
    assert discussions.graphql.call_args.kwargs["after"] == "next"


@pytest.mark.asyncio
async def test_reading_missing_comments_never_creates_discussion(discussions):
    discussions.discussion = AsyncMock(return_value=None)
    page = await discussions.comments("plugin", None, None)
    assert page["discussion"] is None
    assert page["nodes"] == []
    discussions.graphql.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "node",
    [
        None,
        {"discussion": {"id": "other"}},
        {"discussion": {"id": "discussion"}, "replyTo": {"id": "parent"}},
    ],
)
async def test_replies_reject_other_discussions_and_nested_targets(discussions, node):
    discussions.graphql.return_value = {"node": node}
    with pytest.raises(GitHubError):
        await discussions.validate_reply("discussion", "comment")


@pytest.mark.asyncio
async def test_missing_discussion_never_creates_thread_with_user_credentials(
    discussions,
):
    discussions.discussion = AsyncMock(return_value=None)
    with pytest.raises(GitHubError) as caught:
        await discussions.post("plugin", "hello", None)
    assert caught.value.code == "discussion_pending"
    assert caught.value.status == 409
    discussions.graphql.assert_not_called()


@pytest.mark.asyncio
async def test_reply_pagination_stays_in_plugin_discussion(discussions):
    discussions.discussion = AsyncMock(return_value={"id": "discussion"})
    discussions.graphql.side_effect = [
        {"node": {"discussion": {"id": "discussion"}, "replyTo": None}},
        {
            "node": {
                "replies": {
                    "nodes": [{"id": "reply"}],
                    "pageInfo": {"hasNextPage": False},
                }
            }
        },
    ]
    page = await discussions.comments("plugin", "cursor", "comment")
    assert page["nodes"] == [{"id": "reply"}]
    assert discussions.graphql.call_args.kwargs == {"id": "comment", "after": "cursor"}


def test_comment_routes_require_auth_and_validate_posts():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from webui.routes.auth import require_auth
    from webui.routes.github import GitHubRoutes

    app = FastAPI()
    routes = GitHubRoutes(app, SimpleNamespace())
    routes.discussions = AsyncMock()
    routes.register()
    client = TestClient(app)
    assert (
        client.get("/api/github/comments", params={"plugin_id": "plugin"}).status_code
        == 401
    )
    assert (
        client.post(
            "/api/github/comments", json={"plugin_id": "plugin", "body": "hello"}
        ).status_code
        == 401
    )
    app.dependency_overrides[require_auth] = lambda: "admin"
    for payload in [
        {"plugin_id": "invalid\nid", "body": "hello"},
        {"plugin_id": "plugin", "body": "   "},
        {"plugin_id": "plugin", "body": "a" * 10001},
    ]:
        assert client.post("/api/github/comments", json=payload).status_code == 422
    routes.discussions.post.assert_not_called()
    routes.discussions.post.return_value = {"comment": {"id": "comment"}}
    result = client.post(
        "/api/github/comments",
        json={"plugin_id": "plugin", "body": "hello", "reply_to": "parent"},
    )
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    routes.discussions.post.assert_awaited_once_with("plugin", "hello", "parent")


@pytest.mark.asyncio
async def test_existing_app_thread_receives_comment_with_user_credentials(discussions):
    thread = {"id": "app-thread", "url": "https://github.com/discussion"}
    discussions.discussion = AsyncMock(return_value=thread)
    discussions.graphql.return_value = {
        "addDiscussionComment": {"comment": {"id": "comment"}}
    }
    result = await discussions.post("plugin", "hello", None)
    assert result["discussion"] == thread
    discussions.graphql.assert_awaited_once()
    assert "addDiscussionComment" in discussions.graphql.call_args.args[0]
    assert discussions.graphql.call_args.kwargs["discussion"] == "app-thread"
