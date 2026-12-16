from contextlib import AsyncExitStack

import pytest
import pytest_asyncio

from core.provider.model_sources import ModelsDevClient, models_dev, models_dev_client


@pytest.fixture
def model_catalog(monkeypatch, tmp_path):
    client = ModelsDevClient(cache_dir=tmp_path)

    async def download(*args, **kwargs):
        return b'''{
            "openai":{"models":{"m1":{"id":"m1","reasoning":true}}},
            "proxy":{"api":"https://proxy.example/custom/v1","models":{"m1":{"id":"m1","reasoning":false}}}
        }'''

    monkeypatch.setattr(models_dev_client, "_load", client._load)
    monkeypatch.setattr(models_dev, "get_file_content", download)
    return models_dev_client


@pytest_asyncio.fixture
async def start_client():
    async with AsyncExitStack() as stack:
        async def start(client):
            await client.initialize()
            stack.push_async_callback(client.terminate)
            return client

        yield start
