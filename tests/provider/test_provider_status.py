import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from core.chat.session_manager import SessionManager
from core.config import config_loader
from core.config.config_loader import KiraConfig
from core.provider import (
    BaseProvider,
    DecisionModelClient,
    EmbeddingModelClient,
    ImageModelClient,
    LLMModelClient,
    ModelCapabilities,
    ModelLimits,
    ModelMetadata,
    ModelModality,
    ModelType,
    ProviderAPIError,
    ProviderManager,
    ReasoningEffort,
    ReasoningOptions,
    RemoteModelInfo,
    RerankModelClient,
    STTModelClient,
    TTSModelClient,
    VideoModelClient,
)
from webui.routes.auth import require_auth
from webui.routes.providers import ProvidersRoutes


async def record_call(self, *args, **kwargs):
    self.calls = getattr(self, 'calls', 0) + 1
    return 'result'


async def record_stream(self, *args, **kwargs):
    self.calls = getattr(self, 'calls', 0) + 1
    yield 'chunk'


CAPABILITIES = [
    (ModelType.LLM, LLMModelClient, 'chat'),
    (ModelType.TTS, TTSModelClient, 'text_to_speech'),
    (ModelType.STT, STTModelClient, 'speech_to_text'),
    (ModelType.IMAGE, ImageModelClient, 'text_to_image'),
    (ModelType.IMAGE, ImageModelClient, 'image_to_image'),
    (ModelType.VIDEO, VideoModelClient, 'generate_video'),
    (ModelType.EMBEDDING, EmbeddingModelClient, 'embed'),
    (ModelType.RERANK, RerankModelClient, 'rerank'),
    (ModelType.DECISION, DecisionModelClient, 'noul'),
    (ModelType.DECISION, DecisionModelClient, 'choice'),
    (ModelType.DECISION, DecisionModelClient, 'score'),
]


class StubProvider(BaseProvider):
    models = {}
    constructions = 0
    remote_calls = 0

    def __init__(self, *args):
        super().__init__(*args)
        type(self).constructions += 1

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        type(self).remote_calls += 1
        return [RemoteModelInfo(id='model', model_type=model_type)]


for model_type, base, method_name in CAPABILITIES:
    if model_type not in StubProvider.models:
        methods = {
            name: record_call for kind, _, name in CAPABILITIES if kind is model_type
        }
        if model_type is ModelType.LLM:
            methods['chat_stream'] = record_stream
        StubProvider.models[model_type] = type(f'Stub{base.__name__}', (base,), methods)


@pytest.fixture
def manager(monkeypatch, tmp_path):
    monkeypatch.setattr(config_loader, 'CONFIG_PATH', tmp_path / 'config.json')
    monkeypatch.setattr(ProviderManager, '_registry', {'stub': StubProvider})
    monkeypatch.setattr(ProviderManager, '_schemas', {'stub': {'provider_config': []}})
    monkeypatch.setattr(ProviderManager, '_manifests', {})
    monkeypatch.setattr(ProviderManager, '_manifest_dirs', {})
    monkeypatch.setattr(StubProvider, 'constructions', 0)
    monkeypatch.setattr(StubProvider, 'remote_calls', 0)
    instance = object.__new__(ProviderManager)
    instance._providers = {}
    instance.kira_config = KiraConfig({'providers': {}, 'models': {}})
    instance.kira_config['providers']['provider'] = {
        'format': 'stub', 'name': 'Test Provider', 'provider_config': {},
        'model_config': {kind.value: {'model': {}} for kind in ModelType},
    }
    instance.providers_config = instance.kira_config['providers']
    instance._load_providers()
    return instance


@pytest.fixture
def api(manager):
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: 'test'
    routes = ProvidersRoutes(app, SimpleNamespace(
        kira_config=manager.kira_config, provider_manager=manager,
    ))
    routes.register()
    with TestClient(app) as client:
        yield client


@pytest.mark.anyio
async def test_remote_models_delegate_to_provider(manager):
    assert await manager.fetch_remote_models('provider', ModelType.TTS) == [
        RemoteModelInfo(id='model', model_type=ModelType.TTS)
    ]
    assert StubProvider.remote_calls == 1


def test_remote_model_public_fields_preserve_empty_strings_and_metadata():
    model = RemoteModelInfo(
        id="example",
        name="",
        description="Demo",
        model_type=ModelType.LLM,
        metadata=ModelMetadata(release_date="2026-01-01"),
    )
    assert model.to_public_dict() == {
        "id": "example", "name": "", "description": "Demo",
        "metadata": {"release_date": "2026-01-01"},
    }


def test_remote_models_include_known_capabilities(api, monkeypatch):
    async def list_models(self, model_type):
        capabilities = ModelCapabilities(
            reasoning=True, tool_call=False,
            input_modalities=(ModelModality.TEXT, ModelModality.IMAGE),
            output_modalities=(ModelModality.TEXT,),
        )
        return [
            RemoteModelInfo(id='a', metadata=ModelMetadata(capabilities=capabilities)),
            RemoteModelInfo(id='b'),
        ]

    monkeypatch.setattr(StubProvider, 'get_model_list', list_models)
    response = api.get('/api/providers/provider/remote-models')
    assert response.json()['models'] == [
        {'id': 'a', 'metadata': {'capabilities': {
            'reasoning': True, 'tool_call': False,
            'input_modalities': ['text', 'image'], 'output_modalities': ['text'],
        }}},
        {'id': 'b'},
    ]


def test_remote_models_reject_unknown_type_before_listing(api):
    response = api.get('/api/providers/provider/remote-models', params={'model_type': 'unknown'})
    assert response.status_code == 422
    assert StubProvider.remote_calls == 0


def disable(manager):
    config = manager.kira_config['providers']['provider']
    config['status'] = 'inactive'
    manager.set_provider('provider', config)


def test_legacy_provider_enabled_and_disabled_provider_not_loaded_on_restart(manager):
    assert manager.get_provider('provider') is not None
    disable(manager)
    assert manager.get_provider('provider') is None
    assert manager.get_all_providers() == {}
    manager.kira_config.save_config()
    manager.kira_config = KiraConfig({'providers': {}, 'models': {}})
    manager.providers_config = manager.kira_config['providers']
    manager._load_providers()
    assert StubProvider.constructions == 1
    assert manager.get_provider('provider') is None


@pytest.mark.parametrize('kind,base,method_name', CAPABILITIES)
@pytest.mark.anyio
async def test_disabled_provider_blocks_new_and_retained_clients(manager, kind, base, method_name):
    client = manager.get_model_client('provider', 'model', kind)
    assert isinstance(client, base)
    method = getattr(client, method_name)
    assert await method() == 'result'
    pending = method()
    disable(manager)
    with pytest.raises(ProviderAPIError, match='disabled'):
        manager.get_model_client('provider', 'model', kind)
    with pytest.raises(ProviderAPIError, match='disabled'):
        await method()
    with pytest.raises(ProviderAPIError, match='disabled'):
        await pending
    assert client.calls == 1
    config = manager.kira_config['providers']['provider']
    config['status'] = 'active'
    manager.set_provider('provider', config)
    assert await method() == 'result'


@pytest.mark.anyio
async def test_disabled_provider_blocks_deferred_stream_and_remote_requests(manager):
    client = manager.get_model_client('provider', 'model', 'llm')
    assert [chunk async for chunk in client.chat_stream()] == ['chunk']
    stream = client.chat_stream()
    disable(manager)
    with pytest.raises(ProviderAPIError, match='disabled'):
        await anext(stream)
    with pytest.raises(ProviderAPIError, match='disabled'):
        await manager.fetch_remote_models('provider')
    result = await manager.health_check('provider', 'llm', 'model')
    assert result['success'] is False
    assert 'disabled' in result['error']
    assert client.calls == 1
    assert StubProvider.remote_calls == 0


@pytest.mark.parametrize('model_key', [
    'default_llm', 'default_fast_llm', 'default_vlm', 'default_tts', 'default_stt',
    'default_image', 'default_video', 'default_embedding', 'default_rerank',
    'default_decision',
])
def test_disabled_provider_blocks_default_models(manager, model_key):
    manager.kira_config['models'][model_key] = 'provider:model'
    disable(manager)
    with pytest.raises(ProviderAPIError, match='disabled'):
        getattr(manager, f'get_{model_key}')()


def test_status_api_persists_toggle_and_preserves_models_and_config(api, manager):
    assert api.get('/api/providers').json()[0]['status'] == 'active'
    response = api.patch('/api/providers/provider/status', json={'status': 'inactive'})
    assert response.status_code == 200
    assert response.json()['status'] == 'inactive'
    stored = json.loads(config_loader.CONFIG_PATH.read_text(encoding='utf-8'))
    assert stored['providers']['provider']['status'] == 'inactive'
    assert manager.get_provider('provider') is None
    response = api.put('/api/providers/provider', json={
        'name': 'Renamed', 'type': 'stub', 'config': {'option': 'value'},
    })
    assert response.status_code == 200
    assert response.json()['status'] == 'inactive'
    assert response.json()['config'] == {'option': 'value'}
    response = api.post('/api/providers/provider/models', json={
        'model_type': 'llm', 'model_id': 'extra',
    })
    assert response.status_code == 200
    assert manager.get_provider('provider') is None
    model_id = response.json()['model_id']
    response = api.patch('/api/providers/provider/status', json={'status': 'active'})
    assert response.status_code == 200
    assert response.json()['status'] == 'active'
    assert response.json()['name'] == 'Renamed'
    assert response.json()['config'] == {'option': 'value'}
    assert model_id in api.get('/api/providers/provider/models').json()['llm']
    assert manager.get_model_client('provider', model_id, 'llm') is not None


def test_filter_provider_types_by_model_type(api, manager, monkeypatch):
    monkeypatch.setitem(ProviderManager._registry, 'other', SimpleNamespace(models={}))
    assert api.get('/api/provider-types').json() == ['stub', 'other']
    response = api.get('/api/provider-types?details=true&model_type=llm')
    assert [item['id'] for item in response.json()] == ['stub']


def test_provider_responses_include_configured_models(api, manager):
    providers = api.get('/api/providers')
    provider = api.get('/api/providers/provider')
    model_id = manager.get_model_info('provider', 'model', ModelType.LLM).model_id

    assert providers.status_code == provider.status_code == 200
    for item in (providers.json()[0], provider.json()):
        assert item['status'] == 'active'
        assert 'llm' in item['supported_model_types']
        assert item['model_config']['llm'][model_id]['model_name'] == 'model'


@pytest.mark.parametrize('status', ['active', 'inactive'])
def test_create_provider_honors_status(api, manager, status):
    response = api.post('/api/providers', json={'name': 'New', 'type': 'stub', 'status': status})
    assert response.status_code == 201
    provider = response.json()
    assert provider['status'] == status
    assert manager.kira_config['providers'][provider['id']]['status'] == status
    assert (manager.get_provider(provider['id']) is not None) == (status == 'active')


def test_update_provider_honors_explicit_status_and_api_validates_values(api, manager):
    response = api.put('/api/providers/provider', json={
        'name': 'Test Provider', 'type': 'stub', 'status': 'inactive',
    })
    assert response.status_code == 200
    assert response.json()['status'] == 'inactive'
    assert manager.get_provider('provider') is None
    assert api.patch('/api/providers/provider/status', json={'status': 'invalid'}).status_code == 422
    assert api.patch('/api/providers/missing/status', json={'status': 'active'}).status_code == 404


def test_failed_provider_initialization_is_reported_inactive(api, manager, monkeypatch):
    disable(manager)

    def fail_init(self, *args):
        raise ValueError('Invalid test configuration')

    monkeypatch.setattr(StubProvider, '__init__', fail_init)
    response = api.patch('/api/providers/provider/status', json={'status': 'active'})
    assert response.status_code == 200
    assert response.json()['status'] == 'inactive'
    assert manager.get_provider('provider') is None


def test_status_api_without_provider_manager():
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: 'test'
    ProvidersRoutes(app, SimpleNamespace(provider_manager=None)).register()
    with TestClient(app) as client:
        created = client.post('/api/providers', json={'name': 'New', 'type': 'stub'}).json()
        url = f"/api/providers/{created['id']}"
        response = client.patch(f'{url}/status', json={'status': 'inactive'})
        assert response.status_code == 200
        assert response.json()['status'] == 'inactive'
        response = client.put(url, json={'name': 'Renamed', 'type': 'stub'})
        assert response.json()['status'] == 'inactive'
        assert client.patch('/api/providers/missing/status', json={'status': 'active'}).status_code == 404


@pytest.mark.parametrize('previous_status', [None, 'active', 'inactive'])
@pytest.mark.parametrize('failure_stage', ['replace', 'mkdir'])
def test_status_save_failure_rolls_back_without_resetting_provider(
    api, manager, monkeypatch, tmp_path, previous_status, failure_stage,
):
    config = manager.kira_config['providers']['provider']
    if previous_status is not None:
        config['status'] = previous_status
    manager.set_provider('provider', config)
    manager.kira_config.save_config()
    original_file = config_loader.CONFIG_PATH.read_bytes()
    original_provider = manager.get_provider('provider')
    constructions = StubProvider.constructions
    requested_status = 'active' if previous_status == 'inactive' else 'inactive'

    def fail_replace(*args, **kwargs):
        raise PermissionError('Simulated configuration write failure')

    original_replace = config_loader.os.replace
    if failure_stage == 'replace':
        monkeypatch.setattr(config_loader.os, 'replace', fail_replace)
    else:
        original_makedirs = config_loader.os.makedirs

        def fail_config_directory(path, *args, **kwargs):
            if str(path) == str(config_loader.CONFIG_PATH.parent):
                raise PermissionError('Simulated configuration directory failure')
            return original_makedirs(path, *args, **kwargs)

        monkeypatch.setattr(config_loader.os, 'makedirs', fail_config_directory)

    response = api.patch('/api/providers/provider/status', json={'status': requested_status})
    assert response.status_code == 500
    assert response.json()['detail'] == 'Failed to save provider status'
    assert config.get('status') == previous_status
    assert ('status' in config) == (previous_status is not None)
    assert manager.get_provider('provider') is original_provider
    assert StubProvider.constructions == constructions
    assert config_loader.CONFIG_PATH.read_bytes() == original_file
    expected_status = 'inactive' if previous_status == 'inactive' else 'active'
    assert api.get('/api/providers/provider').json()['status'] == expected_status

    if failure_stage == 'replace':
        monkeypatch.setattr(config_loader.os, 'replace', original_replace)
    else:
        monkeypatch.setattr(config_loader.os, 'makedirs', original_makedirs)
    assert config_loader.CONFIG_PATH == tmp_path / 'config.json'
    response = api.patch('/api/providers/provider/status', json={'status': requested_status})
    assert response.status_code == 200
    assert response.json()['status'] == requested_status
    stored = json.loads(config_loader.CONFIG_PATH.read_text(encoding='utf-8'))
    assert stored['providers']['provider']['status'] == requested_status


@pytest.mark.anyio
@pytest.mark.parametrize('kind', list(ModelType))
async def test_health_check_preserves_supported_capabilities(manager, kind):
    result = await manager.health_check('provider', kind.value, 'model')
    supported = kind not in {ModelType.STT, ModelType.IMAGE, ModelType.VIDEO}
    assert result['success'] is supported
    if supported:
        assert result['latency'] >= 0
        assert result['error'] is None
    else:
        assert result['latency'] is None
        assert result['error'] == f'Health check not supported for {kind.value} models'


@pytest.mark.anyio
async def test_health_check_delegates_to_provider_client_override(manager, monkeypatch):
    calls = []

    async def custom_probe(self):
        calls.append(self.model.model_name)
        raise ProviderAPIError('Custom probe failure')

    client_class = StubProvider.models[ModelType.IMAGE]
    monkeypatch.setattr(client_class, 'health_check', custom_probe)
    result = await manager.health_check('provider', 'image', 'model')
    assert calls == ['model']
    assert result == {
        'success': False, 'latency': None, 'error': 'Custom probe failure',
    }


def _session_api(manager, session_db):
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: 'test'
    session_manager = SessionManager(session_db, manager.kira_config)
    ProvidersRoutes(app, SimpleNamespace(
        kira_config=manager.kira_config,
        provider_manager=manager,
        session_manager=session_manager,
    )).register()
    return app, session_manager


def _add_llm_model(manager, provider_id, model_id):
    # providers are already migrated to model_config_version 2 by _load_providers,
    # so new entries need the full versioned shape to pass validate_model_names.
    manager.kira_config['providers'][provider_id]['model_config']['llm'][model_id] = {
        'model_name': model_id, 'config': {}, 'legacy_ids': [model_id],
    }


async def _seed_llm_sessions(session_manager):
    await session_manager.update_session('bili:dm:gone', llm_model='provider:model')
    await session_manager.update_session('bili:dm:kept', llm_model='provider:keep')
    await session_manager.update_session('bili:dm:none', data={'note': 'untouched'})


async def _assert_session_models_preserved(session_manager):
    gone = await session_manager.get_session('bili:dm:gone')
    assert gone.data['llm_model'] == 'provider:model'
    assert (await session_manager.get_session('bili:dm:kept')).data['llm_model'] == 'provider:keep'
    assert (await session_manager.get_session('bili:dm:none')).data == {'note': 'untouched'}


@pytest.mark.anyio
async def test_delete_model_preserves_session_llm_references(manager, session_db):
    _add_llm_model(manager, 'provider', 'keep')
    app, sessions = _session_api(manager, session_db)
    await _seed_llm_sessions(sessions)

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        response = await client.delete('/api/providers/provider/models/llm/model')

    assert response.status_code == 200, response.text
    await _assert_session_models_preserved(sessions)


@pytest.mark.anyio
async def test_sync_models_removal_preserves_session_llm_references(manager, session_db):
    _add_llm_model(manager, 'provider', 'keep')
    app, sessions = _session_api(manager, session_db)
    await _seed_llm_sessions(sessions)

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        response = await client.post('/api/providers/provider/models/sync/llm', json={
            'delete_ids': ['model'],
        })

    assert response.status_code == 200, response.text
    assert response.json()['removed'] == 1
    await _assert_session_models_preserved(sessions)


@pytest.mark.anyio
async def test_delete_provider_preserves_session_llm_references(manager, session_db):
    manager.kira_config['providers']['other'] = {
        'format': 'stub', 'name': 'Other', 'provider_config': {},
        'model_config': {'llm': {'m2': {}}},
    }
    app, sessions = _session_api(manager, session_db)
    await sessions.update_session('bili:dm:gone', llm_model='provider:model')
    await sessions.update_session('bili:dm:kept', llm_model='other:m2')

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        response = await client.delete('/api/providers/provider')

    assert response.status_code == 204
    assert (await sessions.get_session('bili:dm:gone')).data['llm_model'] == 'provider:model'
    assert (await sessions.get_session('bili:dm:kept')).data['llm_model'] == 'other:m2'


@pytest.mark.asyncio
async def test_duplicate_delete_during_save(manager, monkeypatch):
    async def save(self):
        assert not await manager.delete_provider("provider")
        return True

    monkeypatch.setattr(KiraConfig, "save_config_async", save)
    assert await manager.delete_provider("provider")


def test_delete_provider_save_failure_keeps_in_memory_deletion(api, manager, monkeypatch):
    async def fail_save(self):
        raise OSError("disk full")

    monkeypatch.setattr(KiraConfig, "save_config_async", fail_save)
    assert api.delete("/api/providers/provider").status_code == 500
    assert manager.get_provider("provider") is None
    assert "provider" not in manager.providers_config
    assert api.delete("/api/providers/provider").status_code == 404


def test_sync_persists_discovered_metadata_for_runtime(api, manager, monkeypatch):
    metadata = ModelMetadata(
        capabilities=ModelCapabilities(
            tool_call=False, input_modalities=(ModelModality.IMAGE,)
        ),
        limits=ModelLimits(context=4096, input=3000, output=1024),
        reasoning_options=ReasoningOptions(efforts=(ReasoningEffort.HIGH,)),
    )

    async def list_models(self, model_type):
        self.remote_calls += 1
        return [RemoteModelInfo(id="new", metadata=metadata), RemoteModelInfo(id="other")]

    monkeypatch.setattr(StubProvider, "get_model_list", list_models)
    provider = manager.get_provider("provider")
    models = api.get("/api/providers/provider/remote-models").json()["models"]
    assert models[0]["metadata"] == metadata.to_dict()
    result = api.post("/api/providers/provider/models/sync/llm", json={"add_models": models})
    assert result.json()["added"] == 2
    assert provider.remote_calls == 1
    assert manager.get_provider("provider") is provider
    saved = json.loads(config_loader.CONFIG_PATH.read_text(encoding="utf8"))
    manager.kira_config = KiraConfig(saved)
    entries = api.get("/api/providers/provider/models").json()["llm"]
    model_id = next(key for key, entry in entries.items() if entry["model_name"] == "new")
    assert entries[model_id]["metadata"] == metadata.to_dict()
    assert all("metadata" not in entry for key, entry in entries.items() if key != model_id)
    client = manager.get_model_client("provider", model_id, "llm")
    assert client.model.metadata == metadata
    assert client.model.metadata.reasoning_options.efforts[0] is ReasoningEffort.HIGH
    assert client.model.metadata.capabilities.input_modalities[0] is ModelModality.IMAGE
    assert "metadata" not in client.model.model_config


def test_audio_prices_follow_configured_modalities(manager):
    pricing = {"input_audio": 0, "output_audio": 2}
    metadata = ModelMetadata.from_dict(
        {"capabilities": {"input_modalities": ["audio"]}, "pricing": pricing}
    )
    remote = RemoteModelInfo(id="audio", metadata=metadata)
    assert remote.to_public_dict()["metadata"]["pricing"] == {"input_audio": 0}
    assert metadata.pricing.output_audio == 2

    model_id = manager.register_model("provider", "llm", "audio", metadata=metadata)
    entry = manager.get_models("provider")["llm"][model_id]
    assert entry["metadata"]["pricing"] == {"input_audio": 0}

    metadata = ModelMetadata.from_dict({"pricing": pricing})
    manager.update_model("provider", "llm", model_id, metadata=metadata)
    assert "metadata" not in manager.get_models("provider")["llm"][model_id]


def test_sync_rejects_invalid_metadata_before_deleting_models(api, manager):
    result = api.post("/api/providers/provider/models/sync/llm", json={
        "add_models": [{"id": "new", "metadata": {"capabilities": {"input_modalities": ["bad"]}}}],
        "delete_ids": ["model"],
    })
    assert result.status_code == 422
    assert manager.get_model_info("provider", "model", "llm") is not None


def test_manual_metadata_survives_config_edit_but_not_rename(api, manager):
    provider = manager.get_provider("provider")
    response = api.post("/api/providers/provider/models", json={
        "model_type": "llm", "model_name": "manual",
        "metadata": {"limits": {"context": 123}, "reasoning_options": {"efforts": ["low"]}},
    })
    model_id = response.json()["model_id"]
    assert manager.update_model("provider", "llm", model_id, {"timeout": 7}, "manual")
    model = manager.get_model_info("provider", model_id)
    assert model.metadata.limits.context == 123
    assert model.metadata.reasoning_options.efforts == (ReasoningEffort.LOW,)
    assert manager.update_model("provider", "llm", model_id, model_name="replacement")
    assert manager.get_model_info("provider", model_id).metadata == ModelMetadata()
    assert manager.delete_model("provider", "llm", model_id)
    assert manager.get_provider("provider") is provider


def test_model_lookup_and_edit_metadata(api, manager, monkeypatch):
    metadata = ModelMetadata(limits=ModelLimits(context=8192))

    async def list_models(self, model_type):
        assert model_type is ModelType.LLM
        return [RemoteModelInfo(id="model", metadata=metadata)]

    monkeypatch.setattr(StubProvider, "get_model_list", list_models)
    result = api.get("/api/providers/provider/model-metadata",
                     params={"model_type": "llm", "model_name": " model "})
    assert result.json() == metadata.to_dict()
    path = "/api/providers/provider/models/llm/model"
    data = {"capabilities": {"tool_call": False, "input_modalities": ["text", "image"]},
            "limits": {"context": 4096}, "reasoning_options": {"toggle": True}}
    assert api.put(path, json={"metadata": data}).is_success
    assert manager.get_model_info("provider", "model", "llm").metadata.to_dict() == data
    assert api.put(path, json={"metadata": {"reasoning_options": {"efforts": ["bad"]}}}).status_code == 422
    assert api.put(path, json={"metadata": {}}).is_success
    assert manager.get_model_info("provider", "model", "llm").metadata == ModelMetadata()


@pytest.mark.parametrize(
    "listed_type, fallback_type, expected",
    [
        (ModelType.TTS, None, {"limits": {"input": 100}}),
        (None, None, {"limits": {"input": 100}}),
        (ModelType.LLM, ModelType.TTS, {"limits": {"input": 200}}),
        (ModelType.LLM, ModelType.LLM, {}),
    ],
)
def test_manual_lookup_checks_model_type(api, monkeypatch, listed_type, fallback_type, expected):
    from core.provider.model_sources import models_dev_client

    async def list_models(self, model_type):
        assert model_type is ModelType.TTS
        return [RemoteModelInfo(
            id="model", model_type=listed_type, metadata=ModelMetadata(limits=ModelLimits(input=100))
        )]

    async def enrich(models, **kwargs):
        assert fallback_type is not None
        return [RemoteModelInfo(
            id="model", model_type=fallback_type, metadata=ModelMetadata(limits=ModelLimits(input=200))
        )]

    monkeypatch.setattr(StubProvider, "get_model_list", list_models)
    monkeypatch.setattr(models_dev_client, "enrich_models", enrich)
    result = api.get("/api/providers/provider/model-metadata",
                     params={"model_type": "tts", "model_name": "model"})
    assert result.status_code == 200
    assert result.json() == expected


def test_manual_lookup_falls_back_for_unlisted_model(api, monkeypatch):
    from core.provider.model_sources import models_dev_client

    async def enrich(models, **kwargs):
        assert models == [RemoteModelInfo(id="custom/model")]
        return [RemoteModelInfo(id="custom/model", metadata=ModelMetadata(
            capabilities=ModelCapabilities(reasoning=True)
        ))]

    monkeypatch.setattr(models_dev_client, "enrich_models", enrich)
    result = api.get("/api/providers/provider/model-metadata",
                     params={"model_type": "llm", "model_name": "custom/model"})
    assert result.json() == {"capabilities": {"reasoning": True}}


@pytest.mark.anyio
async def test_lazy_client_concurrent_use_and_reload(manager, monkeypatch):
    events = []

    async def initialize(self):
        events.append("init")
        await asyncio.sleep(0)

    async def terminate(self):
        events.append("close")

    cls = StubProvider.models[ModelType.LLM]
    monkeypatch.setattr(cls, "initialize", initialize)
    monkeypatch.setattr(cls, "terminate", terminate)
    client = manager.get_model_client("provider", "model", "llm")
    model_id = client.model.model_id
    assert manager.get_model_client("provider", model_id) is client
    stream = client.chat_stream()
    assert events == []
    assert await asyncio.gather(client.chat(), anext(stream)) == ["result", "chunk"]
    await stream.aclose()
    assert events == ["init"]

    metadata = ModelMetadata(limits=ModelLimits(context=4096))
    manager.update_model("provider", "llm", model_id, metadata=metadata)
    assert client.model.metadata == metadata
    await client.chat()
    assert events == ["init"]

    manager.update_model("provider", "llm", model_id, config={"reasoning_effort": "high"})
    assert client.model.model_config["reasoning_effort"] == "high"
    await manager.wait_for_client_cleanup()
    assert events == ["init", "close"]
    assert manager.get_model_client("provider", model_id) is client
    await client.chat()
    assert events == ["init", "close", "init"]
    disable(manager)
    await manager.wait_for_client_cleanup()
    assert events[-1] == "close"
    config = manager.kira_config["providers"]["provider"]
    config["status"] = "active"
    manager.set_provider("provider", config)
    assert manager.get_model_client("provider", model_id) is client
    await client.chat()
    await manager.terminate()
    assert events == ["init", "close"] * 3
    with pytest.raises(ProviderAPIError):
        await client.chat()


@pytest.mark.anyio
async def test_managed_openai_reuses_transport_and_refreshes_key(manager, monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from core.provider import LLMRequest
    from core.provider.openai_compatible import OpenAICompatibleLLMClient

    transports = []

    def build(self):
        sdk = MagicMock()
        sdk.close = AsyncMock()
        sdk.chat.completions.create = AsyncMock(return_value=SimpleNamespace(choices=[]))
        transports.append((self.model.provider_config.get("api_key"), sdk))
        return sdk

    monkeypatch.setitem(StubProvider.models, ModelType.LLM, OpenAICompatibleLLMClient)
    monkeypatch.setattr(OpenAICompatibleLLMClient, "_build_client", build)
    client = manager.get_model_client("provider", "model", "llm")
    assert not transports
    for _ in range(2):
        await client.chat(LLMRequest())
    assert len(transports) == 1
    response = MagicMock()
    response.close = AsyncMock()
    response.__aexit__.side_effect = response.close
    transports[0][1].chat.completions.create.return_value = response
    assert [chunk async for chunk in client.chat_stream(LLMRequest())] == []
    response.__aexit__.assert_awaited_once()
    transports[0][1].close.assert_not_awaited()
    config = manager.kira_config["providers"]["provider"]
    config["provider_config"]["api_key"] = "new"
    manager.set_provider("provider", config)
    await client.chat(LLMRequest())
    assert [key for key, _ in transports] == [None, "new"]
    transports[0][1].close.assert_awaited_once()
    manager.delete_model("provider", "llm", client.model.model_id)
    await manager.wait_for_client_cleanup()
    transports[1][1].close.assert_awaited_once()
    with pytest.raises(ProviderAPIError, match="no longer available"):
        await client.chat(LLMRequest())


@pytest.mark.anyio
async def test_unload_plugin_invalidates_even_disabled_clients(manager):
    client = manager.get_model_client("provider", "model", "llm")
    await client.chat()
    disable(manager)
    manager.remove_provider_instances_by_format("stub")
    config = manager.kira_config["providers"]["provider"]
    config["status"] = "active"
    manager.set_provider("provider", config)
    assert manager.get_model_client("provider", "model", "llm") is not client
    with pytest.raises(ProviderAPIError, match="no longer available"):
        await client.chat()
    await manager.terminate()


@pytest.mark.anyio
async def test_failed_model_save_keeps_cached_client(manager, monkeypatch):
    client = manager.get_model_client("provider", "model", "llm")
    await client.chat()
    original = client.model

    def fail_save(self, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(KiraConfig, "save_config", fail_save)
    with pytest.raises(OSError, match="disk full"):
        manager.update_model("provider", "llm", original.model_id, model_name="changed")
    assert client.model is original
    assert await client.chat() == "result"
    await manager.terminate()


@pytest.mark.anyio
async def test_sync_removal_during_initialization_cannot_revive_client(manager, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()

    async def initialize(self):
        started.set()
        await release.wait()

    monkeypatch.setattr(StubProvider.models[ModelType.LLM], "initialize", initialize)
    client = manager.get_model_client("provider", "model", "llm")
    pending = asyncio.create_task(client.chat())
    await asyncio.wait_for(started.wait(), timeout=2)
    manager.sync_models("provider", "llm", [], ["model"])
    release.set()
    with pytest.raises(ProviderAPIError, match="no longer available"):
        await pending
    await manager.wait_for_client_cleanup()
    assert not hasattr(client, "calls")
    assert not client._initialized


@pytest.mark.anyio
async def test_client_initialization_failure_can_retry(manager, monkeypatch):
    from unittest.mock import AsyncMock

    initialize = AsyncMock(side_effect=[RuntimeError("failed"), None])
    terminate = AsyncMock()
    cls = StubProvider.models[ModelType.LLM]
    monkeypatch.setattr(cls, "initialize", initialize)
    monkeypatch.setattr(cls, "terminate", terminate)
    client = manager.get_model_client("provider", "model", "llm")
    with pytest.raises(RuntimeError, match="failed"):
        await client.chat()
    terminate.assert_awaited_once()
    assert await client.chat() == "result"
    await manager.terminate()
    assert terminate.await_count == 2


@pytest.mark.anyio
@pytest.mark.parametrize(
    "module, name, kind",
    [
        ("openai", "OpenAIImageClient", ModelType.IMAGE),
        ("anthropic", "AnthropicCompatibleLLMClient", ModelType.LLM),
        ("deepseek", "DeepSeekSTTClient", ModelType.STT),
        ("gptsovits", "GptSovitsTTSClient", ModelType.TTS),
        ("volcengine", "VolcengineVideoClient", ModelType.VIDEO),
        ("modelscope", "ModelScopeEmbeddingClient", ModelType.EMBEDDING),
        ("aliyun_bailian", "BailianRerankClient", ModelType.RERANK),
        ("aliyun_bailian", "BailianCosyVoiceTTSClient", ModelType.TTS),
        ("aliyun_bailian", "BailianDecisionClient", ModelType.DECISION),
        ("typesafe", "TypeSafeDecisionClient", ModelType.DECISION),
    ],
)
async def test_concrete_client_releases_transport(manager, monkeypatch, module, name, kind):
    from importlib import import_module

    cls = getattr(import_module(f"core.provider.src.{module}.model_clients"), name)
    monkeypatch.setitem(StubProvider.models, kind, cls)
    monkeypatch.setattr(cls, "health_check", record_call)
    config = manager.kira_config["providers"]["provider"]
    config["provider_config"].update(api_key="test", base_url="https://example.invalid/v1")
    client = manager.get_model_client("provider", "model", kind)
    assert {"client", "_initialized", "_closing"} <= vars(client).keys()
    assert client.client is None
    await client.health_check()
    transport = client.client
    assert transport is not None
    await client.health_check()
    assert client.client is transport
    await manager.terminate()
    assert client.client is None
    if name in {"GptSovitsTTSClient", "BailianCosyVoiceTTSClient"}:
        assert transport.closed
    else:
        closed = transport.is_closed
        assert closed() if callable(closed) else closed


@pytest.mark.anyio
async def test_plugin_provider_cannot_be_recreated_during_cleanup(manager, monkeypatch):
    from core.plugin import registry
    from core.plugin.manager import PluginComponents, PluginManager

    started, release = asyncio.Event(), asyncio.Event()

    async def terminate(self):
        started.set()
        await release.wait()

    monkeypatch.setattr(StubProvider.models[ModelType.LLM], "terminate", terminate)
    components = PluginComponents()
    components.register_provider("stub", {"class": StubProvider})
    monkeypatch.setitem(registry._plugin_components, "cleanup-race", components)
    plugins = object.__new__(PluginManager)
    plugins.ctx = SimpleNamespace(provider_mgr=manager)
    client = manager.get_model_client("provider", "model", "llm")
    await client.chat()
    cleanup = asyncio.create_task(plugins.unregister_plugin_provider("cleanup-race", "stub"))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        manager.set_provider("provider", manager.kira_config["providers"]["provider"])
        assert manager.get_provider("provider") is None
    finally:
        release.set()
        removed = await asyncio.wait_for(cleanup, timeout=2)
    assert removed is True
    assert manager.get_provider("provider") is None
    assert manager.get_provider_class("stub") is None
    with pytest.raises(ProviderAPIError, match="no longer available"):
        await client.chat()


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("keyword_request", [False, True])
async def test_managed_llm_resolves_media_before_custom_client(
    manager, monkeypatch, tmp_path, streaming, keyword_request,
):
    from copy import deepcopy

    from core.chat.message_elements import Image
    from core.provider import LLMRequest
    from core.utils import media_refs
    from tests.image_samples import PNG_DATA_URL

    monkeypatch.setattr(media_refs, "get_data_path", lambda: tmp_path)
    reference = await media_refs.store_session_media(Image(PNG_DATA_URL), "session", "message")
    request = LLMRequest(messages=[{
        "role": "user", "content": [reference], "_extra": {"internal": True},
    }])
    original = deepcopy(request)
    received = []

    async def chat(self, request, **kwargs):
        received.append(request)
        return "reply"

    async def chat_stream(self, request, **kwargs):
        received.append(request)
        yield "reply"

    client_type = StubProvider.models[ModelType.LLM]
    monkeypatch.setattr(client_type, "chat", chat)
    monkeypatch.setattr(client_type, "chat_stream", chat_stream)
    client = manager.get_model_client("provider", "model", ModelType.LLM)
    args = () if keyword_request else (request,)
    kwargs = {"request": request} if keyword_request else {}
    try:
        if streaming:
            assert [chunk async for chunk in client.chat_stream(*args, **kwargs)] == ["reply"]
        else:
            assert await client.chat(*args, **kwargs) == "reply"
        prepared, = received
        assert prepared is not request
        assert prepared.messages[0].content == [{
            "type": "image_url", "image_url": {"url": PNG_DATA_URL, "detail": "high"},
        }]
        assert prepared.messages[0].extra == {}
        assert request.messages == original.messages
        assert prepared.tool_set is request.tool_set
    finally:
        await manager.terminate()


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("append_dictionary", [False, True])
async def test_managed_openai_preserves_message_extensions(
    manager, monkeypatch, streaming, append_dictionary,
):
    from copy import deepcopy
    from unittest.mock import AsyncMock, MagicMock

    from core.agent.message import OpenAIMessage
    from core.provider import LLMRequest
    from core.provider.openai_compatible import OpenAICompatibleLLMClient

    message = {"role": "assistant", "content": "Answer:", "prefix": True,
               "custom_options": {"enabled": False}, "_extra": {"private": True}}
    request = LLMRequest(messages=[] if append_dictionary else [message])
    if append_dictionary:
        request.messages.append(message)
    original = deepcopy(request.messages)
    sdk = MagicMock()
    stream = MagicMock()
    stream.__aiter__.return_value = []
    sdk.close = AsyncMock()
    sdk.chat.completions.create = AsyncMock(
        return_value=stream if streaming else SimpleNamespace(choices=[]),
    )
    monkeypatch.setitem(StubProvider.models, ModelType.LLM, OpenAICompatibleLLMClient)
    monkeypatch.setattr(OpenAICompatibleLLMClient, "_build_client", lambda self: sdk)
    client = manager.get_model_client("provider", "model", "llm")
    try:
        if streaming:
            assert [chunk async for chunk in client.chat_stream(request)] == []
        else:
            await client.chat(request)
        sent, = sdk.chat.completions.create.await_args.kwargs["messages"]
        assert sent == {key: value for key, value in message.items() if key != "_extra"}
        assert request.messages == original
        if not append_dictionary:
            assert isinstance(request.messages[0], OpenAIMessage)
            stored = request.messages[0].to_memory_dict()
            assert stored["prefix"] is True
            assert stored["_extra"]["private"] is True
    finally:
        await manager.terminate()


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("change", ["reload", "disable", "remove"])
async def test_readiness_checked_after_media_resolution(manager, monkeypatch, streaming, change):
    from core.provider import LLMRequest
    import core.provider.provider_manager as module

    started, release = asyncio.Event(), asyncio.Event()

    async def resolve(messages):
        started.set()
        await release.wait()
        return [{"role": "user", "content": "resolved"}]

    async def initialize(self):
        self.resource_available = True

    async def terminate(self):
        self.resource_available = False

    async def chat(self, request=None):
        assert self.resource_available
        self.calls = getattr(self, "calls", 0) + 1
        return "reply"

    async def chat_stream(self, request):
        assert self.resource_available
        self.calls += 1
        yield "reply"

    cls = StubProvider.models[ModelType.LLM]
    for name, method in {"initialize": initialize, "terminate": terminate,
                         "chat": chat, "chat_stream": chat_stream}.items():
        monkeypatch.setattr(cls, name, method)
    monkeypatch.setattr(module, "resolve_media_references", resolve)
    client = manager.get_model_client("provider", "model", "llm")
    await client.chat()

    async def invoke():
        request = LLMRequest(messages=[{"role": "user", "content": "image"}])
        if streaming:
            return [chunk async for chunk in client.chat_stream(request)]
        return await client.chat(request)

    pending = asyncio.create_task(invoke())
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        if change == "reload":
            config = manager.kira_config["providers"]["provider"]
            config["provider_config"]["api_key"] = "new"
            manager.set_provider("provider", config)
        elif change == "disable":
            disable(manager)
        else:
            manager.delete_model("provider", "llm", client.model.model_id)
        await manager.wait_for_client_cleanup()
        assert not client.resource_available
        release.set()
        if change == "reload":
            assert await asyncio.wait_for(pending, timeout=2) == (["reply"] if streaming else "reply")
            assert client.calls == 2
        else:
            with pytest.raises(ProviderAPIError):
                await asyncio.wait_for(pending, timeout=2)
            assert client.calls == 1
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await manager.terminate()


def test_create_saves_complete_provider_once(api, manager, monkeypatch):
    writes = []
    write = KiraConfig._write_config

    def capture(self, data, revision, **kwargs):
        writes.append(data)
        return write(self, data, revision, **kwargs)

    monkeypatch.setattr(KiraConfig, "_write_config", capture)
    response = api.post("/api/providers", json={
        "name": "New", "type": "stub", "status": "inactive", "config": {"key": "value"},
    })
    assert response.status_code == 201
    assert len(writes) == 1
    config = writes[0]["providers"][response.json()["id"]]
    assert config["name"] == "New"
    assert config["status"] == "inactive"
    assert config["provider_config"]["key"] == "value"


@pytest.mark.parametrize("method,path", [("post", ""), ("put", "/provider")])
def test_user_provider_write_failure_preserves_state(api, manager, monkeypatch, method, path):
    from copy import deepcopy

    def fail(*args, **kwargs):
        raise OSError("disk full")

    before = deepcopy(manager.kira_config["providers"])
    instances = manager.get_all_providers()
    disk = config_loader.CONFIG_PATH.read_bytes()
    monkeypatch.setattr(KiraConfig, "_write_config", fail)
    response = api.request(method, "/api/providers" + path, json={
        "name": "Changed", "type": "stub", "config": {"key": "new"},
    })
    assert response.status_code == 500
    assert manager.kira_config["providers"] == before
    assert manager.get_all_providers() == instances
    assert config_loader.CONFIG_PATH.read_bytes() == disk
