"""Plugin comments stored in the KiraAI community Discussions repository."""

from core.utils.github import GitHubConnection, GitHubError

CATEGORY_ID = "DIC_kwDOWOXhCs4DNJC6"
COMMENT_FIELDS = "id body createdAt url author { login avatarUrl }"
PAGE_FIELDS = "pageInfo { endCursor hasNextPage }"


class GitHubDiscussions:
    def __init__(self, connection: GitHubConnection):
        self.connection = connection

    async def graphql(self, query: str, **variables):
        authorization = await self.connection.current()
        response = await self.connection.request(
            "POST",
            "/graphql",
            token=authorization.access_token,
            json={"query": query, "variables": variables},
        )
        await self.connection.check_authorized_response(authorization, response)
        try:
            payload = response.json()
            if payload.get("errors"):
                raise GitHubError("api", response.text, 502)
            data = payload["data"]
            if not isinstance(data, dict):
                raise ValueError("Invalid GraphQL data")
            return data
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise GitHubError("api", response.text, 502) from exc

    async def discussion(self, plugin_id: str):
        title = f"[Plugin Comments] {plugin_id}"
        cursor = None
        # Category listing avoids search-index delays after creating a discussion.
        for _ in range(100):
            data = await self.graphql(
                """query($category:ID!, $after:String) {
                  repository(owner:"KiraAI-Dev", name:"KiraAI-Plugins") {
                    discussions(first:100, categoryId:$category, after:$after, orderBy:{field:CREATED_AT, direction:ASC}) {
                      nodes { id title url } pageInfo { endCursor hasNextPage }
                    }
                  }
                }""",
                category=CATEGORY_ID,
                after=cursor,
            )
            page = data["repository"]["discussions"]
            for node in page["nodes"]:
                if node["title"] == title:
                    return node
            if not page["pageInfo"]["hasNextPage"]:
                return None
            cursor = page["pageInfo"]["endCursor"]
        raise GitHubError(
            "api", "Plugin discussion lookup exceeded its page budget", 502
        )

    async def comments(self, plugin_id: str, after: str | None, reply_to: str | None):
        discussion = await self.discussion(plugin_id)
        if not discussion:
            return {
                "discussion": None,
                "nodes": [],
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }
        if reply_to:
            await self.validate_reply(discussion["id"], reply_to)
            query = (
                "query($id:ID!, $after:String) { node(id:$id) { ... on DiscussionComment { "
                "replies(first:20, after:$after) { nodes { "
                + COMMENT_FIELDS
                + " } "
                + PAGE_FIELDS
                + " } } } }"
            )
            data = await self.graphql(query, id=reply_to, after=after)
            node = data.get("node")
            if not node:
                raise GitHubError("api", "Reply target is no longer available", 404)
            page = node["replies"]
        else:
            query = (
                "query($id:ID!, $after:String) { node(id:$id) { ... on Discussion { "
                "comments(first:20, after:$after) { nodes { "
                + COMMENT_FIELDS
                + " replies(first:20) { nodes { "
                + COMMENT_FIELDS
                + " } "
                + PAGE_FIELDS
                + " } } "
                + PAGE_FIELDS
                + " } } } }"
            )
            data = await self.graphql(query, id=discussion["id"], after=after)
            node = data.get("node")
            if not node:
                raise GitHubError(
                    "api", "Plugin discussion is no longer available", 404
                )
            page = node["comments"]
        return {"discussion": discussion, **page}

    async def validate_reply(self, discussion_id: str, reply_to: str):
        data = await self.graphql(
            """query($id:ID!) { node(id:$id) { ... on DiscussionComment {
              discussion { id } replyTo { id }
            } } }""",
            id=reply_to,
        )
        node = data.get("node")
        if (
            not node
            or (node.get("discussion") or {}).get("id") != discussion_id
            or node.get("replyTo")
        ):
            raise GitHubError(
                "api",
                "Reply target must be a top-level comment in this plugin discussion",
                400,
            )

    async def post(self, plugin_id: str, body: str, reply_to: str | None):
        discussion = await self.discussion(plugin_id)
        if not discussion:
            raise GitHubError(
                "discussion_pending",
                "The GitHub App has not created a discussion for this plugin yet.",
                409,
            )
        if reply_to:
            await self.validate_reply(discussion["id"], reply_to)
        data = await self.graphql(
            "mutation($discussion:ID!, $body:String!, $reply:ID) { "
            "addDiscussionComment(input:{discussionId:$discussion, body:$body, replyToId:$reply}) { "
            "comment { " + COMMENT_FIELDS + " } } }",
            discussion=discussion["id"],
            body=body,
            reply=reply_to,
        )
        return {
            "discussion": discussion,
            "comment": data["addDiscussionComment"]["comment"],
        }
