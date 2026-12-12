import json
from pathlib import Path

from core.config.config_field import build_fields

PROVIDER_DIR = Path(__file__).resolve().parents[1] / "core" / "provider" / "src"


def _tts_fields(provider):
    schema = json.loads((PROVIDER_DIR / provider / "schema.json").read_text("utf-8"))
    return {
        field.key: field.to_dict()
        for field in build_fields(schema["model_config"]["tts"])
    }


def test_tts_advanced_keeps_only_common_extra_body():
    openai = _tts_fields("openai")
    siliconflow = _tts_fields("siliconflow_cn")

    for fields in (openai, siliconflow):
        section = fields["section_advanced"]
        assert section["type"] == "section"
        assert section["collapsed"] is True
        assert list(section["fields"]) == ["extra_body"]
        assert "streaming_extra_body" not in fields
        assert "streaming_extra_body" not in section["fields"]
        assert "extra_body" not in fields
        child = section["fields"]["extra_body"]
        assert child["type"] == "json"
        assert child["default"] == {}

    en_field = openai["section_advanced"]["fields"]["extra_body"]
    zh_field = siliconflow["section_advanced"]["fields"]["extra_body"]
    assert en_field["name"] == "Extra Body"
    assert zh_field["name"] == "自定义请求体"
    assert en_field["locales"]["zh"] == {
        "name": zh_field["name"],
        "hint": zh_field["hint"],
    }
    assert zh_field["locales"]["en"] == {
        "name": en_field["name"],
        "hint": en_field["hint"],
    }
    assert "JSON object" in en_field["hint"]
    assert "JSON 对象" in zh_field["hint"]
    assert "override" in en_field["hint"].lower()
    assert "覆盖" in zh_field["hint"]


def test_openai_tts_voice_name_is_free_text_and_defaults_empty():
    voice = _tts_fields("openai")["voice_name"]

    assert voice["type"] == "string"
    assert voice["default"] == ""
    assert "options" not in voice
    assert "voice" in voice["name"].lower()
    assert "voice" in voice["locales"]["zh"]["name"].lower()
    assert "empty" in voice["hint"].lower()
    assert "extra body" in voice["hint"].lower()
    assert "voice" in voice["hint"].lower()
    assert "留空" in voice["locales"]["zh"]["hint"]
    assert "自定义请求体" in voice["locales"]["zh"]["hint"]
    assert "voice" in voice["locales"]["zh"]["hint"]


def test_openai_tts_response_format_is_top_level_after_voice_name():
    schema = json.loads((PROVIDER_DIR / "openai" / "schema.json").read_text("utf-8"))
    tts_schema_keys = list(schema["model_config"]["tts"])
    assert tts_schema_keys[:2] == ["voice_name", "response_format"]

    fields = _tts_fields("openai")
    assert list(fields)[:2] == ["voice_name", "response_format"]

    fmt = fields["response_format"]
    assert fmt["type"] == "string"
    assert fmt["default"] == "mp3"
    assert fmt["options"] == ["mp3", "opus", "aac", "flac", "wav"]
    assert fmt["options"][0] == fmt["default"]
    assert "pcm" not in fmt["options"]

    # It stays outside the advanced section, which only keeps extra_body.
    section = fields["section_advanced"]
    assert "response_format" not in section["fields"]
    assert list(section["fields"]) == ["extra_body"]

    assert fmt["name"] == "Audio Format"
    assert fmt["locales"]["zh"]["name"] == "音频格式"

    en_hint = fmt["hint"].lower()
    zh_hint = fmt["locales"]["zh"]["hint"]
    assert "mp3" in en_hint
    assert "provider" in en_hint
    assert "extra body" in en_hint
    assert "override" in en_hint
    assert "pcm" not in en_hint
    assert "mp3" in zh_hint
    assert "服务商" in zh_hint
    assert "自定义请求体" in zh_hint
    assert "覆盖" in zh_hint
    assert "pcm" not in zh_hint
    assert "裸音频" not in zh_hint


def test_siliconflow_tts_keeps_voice_id_field():
    voice = _tts_fields("siliconflow_cn")["voice_name"]
    assert voice["type"] == "string"
    assert voice["default"] == "speech:xxxx:xxxx:xxxxxx"
    assert voice["name"] == "声音ID"
    assert voice["locales"]["en"]["name"] == "Voice ID"
