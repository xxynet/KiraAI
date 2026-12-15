import httpx

from ..model_info import ModelType, RemoteModelInfo


async def fetch_openai_models(
    base_url: str, api_key: str, *, model_type: ModelType | None = None
) -> list[RemoteModelInfo]:
    """Only set model_type when the endpoint lists a single capability."""
    headers = {"Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(f"{base_url}/models", headers=headers)
        response.raise_for_status()
        data = response.json()

    models = []
    for item in data.get("data", []):
        model_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        models.append(
            RemoteModelInfo(
                id=model_id,
                name=item.get("name", model_id),
                description=item.get("description", ""),
                model_type=model_type,
            )
        )
    return models
