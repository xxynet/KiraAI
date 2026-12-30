import httpx

from ..model_info import ModelLimits, ModelMetadata, ModelType, RemoteModelInfo


def parse_model_limits(item: dict) -> ModelLimits:
    """Read explicit context limits, never infer them from output token caps."""
    limits = item.get("limits")
    limit = item.get("limit")
    for value in (
        item.get("context_length"),
        item.get("context_window"),
        item.get("max_model_len"),
        limits.get("context") if isinstance(limits, dict) else None,
        limit.get("context") if isinstance(limit, dict) else None,
    ):
        if (
            isinstance(value, str)
            and value.isascii()
            and value.isdecimal()
            and len(value) <= 16
        ):
            value = int(value)
        if type(value) is int and 0 < value < 2**53:
            return ModelLimits(context=value)
    return ModelLimits()


async def fetch_openai_models(
    base_url: str,
    api_key: str,
    *,
    model_type: ModelType | None = None,
    proxy: str | None = None,
) -> list[RemoteModelInfo]:
    """Only set model_type when the endpoint lists a single capability."""
    headers = {"Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(timeout=10, proxy=proxy) as client:
        response = await client.get(f"{base_url}/models", headers=headers)
        response.raise_for_status()
        data = response.json()

    models = []
    for item in data.get("data", []):
        model_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        owner = item.get("owned_by")
        models.append(
            RemoteModelInfo(
                id=model_id,
                owned_by=owner.strip().lower()
                if isinstance(owner, str) and owner.strip()
                else None,
                name=item.get("name", model_id),
                description=item.get("description", ""),
                model_type=model_type,
                metadata=ModelMetadata(limits=parse_model_limits(item)),
            )
        )
    return models
