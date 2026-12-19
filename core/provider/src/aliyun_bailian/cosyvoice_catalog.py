"""Regional availability for native CosyVoice models, including legacy v1."""

COSYVOICE_CATALOG = [
    {
        "id": "cosyvoice-v3.5-plus",
        "regions": ("beijing",),
        "name": "CosyVoice v3.5 Plus",
        "description": "Official CosyVoice TTS (clone + design + instruct)",
    },
    {
        "id": "cosyvoice-v3.5-flash",
        "regions": ("beijing",),
        "name": "CosyVoice v3.5 Flash",
        "description": "Official CosyVoice TTS flash (clone + design + instruct)",
    },
    {
        "id": "cosyvoice-v3-plus",
        "regions": ("beijing", "singapore"),
        "name": "CosyVoice v3 Plus",
        "description": "Official CosyVoice TTS (clone + design)",
    },
    {
        "id": "cosyvoice-v3-flash",
        "regions": ("beijing", "singapore"),
        "name": "CosyVoice v3 Flash",
        "description": "Official CosyVoice TTS flash (clone + design + instruct)",
    },
    {
        "id": "cosyvoice-v2",
        "regions": ("beijing",),
        "name": "CosyVoice v2",
        "description": "Official CosyVoice TTS v2 (clone)",
    },
    {
        "id": "cosyvoice-v1",
        "regions": ("beijing",),
        "name": "CosyVoice v1",
        "description": "Official CosyVoice TTS v1 (legacy)",
    },
]


def supports_cosyvoice_region(model_id: str, region: str) -> bool:
    """Let DashScope decide availability for new or custom models."""
    for model in COSYVOICE_CATALOG:
        if model["id"] == model_id:
            return region in model["regions"]
    return True
