VERSION = "v3.5.7"

DEFAULT_CONFIG = {
    "bot_config": {
        "bot": {
            "max_memory_length": 10,
            "memory_overflow_discard_count": 1,
            "max_message_interval": 2,
            "max_buffer_messages": 5,
            "min_message_delay": 2,
            "max_message_delay": 5,
            "dynamic_prompt_position": "latest_user",
            "memory_prompt_position": "latest_user",
        },
        "agent": {
            "max_tool_loop": 5,
            "max_tool_calls_per_turn": 5,
            "tool_call_timeout": 60,
            "max_tool_output_tokens": 10000,
        },
        "subagent": {
            "session_retention_hours": 0,
            "max_concurrent_per_session": 4,
        },
        "cache": {
            "max_size_mb": 50,
            "max_files": 50,
            "max_age_hours": 24,
            "check_interval_minutes": 5,
        },
        "message_history_cleanup": {
            "enabled": True,
            "max_age_days": 0,
            "max_messages_per_session": 500,
            "cleanup_interval_seconds": 3600,
        },
        "image_compression": {
            "enabled": False,
            "max_size": 1280,
            "quality": 95,
            "min_file_size_mb": 1,
        },
        "image_generation": {"mode": "tool"},
        "capabilities": {
            "image_recognition": {
                "enabled": True,
                "mode": "vlm_description",
                "desc_prompt": "",
            },
            "tts": {"enabled": True},
            "stt": {"enabled": True},
            "image_generation": {"enabled": True},
            "video_generation": {"enabled": False},
            "forward_parsing": {"enabled": True},
        },
    },
    "locale": {"lang": None, "TZ": None},
    "onboarding": {
        "completed": False,
        "version": 1,
    },
    "providers": {},  # ID: Provider config dict
    "models": {
        "default_llm": None,  # Provider ID - Model ID
        "default_fast_llm": None,
        "default_vlm": None,
        "default_tts": None,
        "default_stt": None,
        "default_image": None,
        "default_embedding": None,
        "default_rerank": None,
        "default_video": None,
        "default_decision": None,
    },
    "adapters": {},  # ID: Adapter config dict
    "security": {
        "login_rate_limit": {
            "enabled": True,
            "window_seconds": 60,
            "max_failures": 5,
            "global_enabled": True,
            "global_max_failures": 30,
        },
        "trust_proxy_headers": False,
        "trusted_proxies": [],
    },
    "network": {"pypi_mirror": None, "github_mirror": "auto", "http_proxy": None},
    "telemetry": {"enabled": True, "client_uuid": None, "secret_key": None},
    "database": {"url": None, "echo": False},
    "logging": {
        "log_level": "INFO",
        "log_file_path": None,  # None = {data_path}/log.log
        "log_file_max_size": 10,  # MB
    },
}
