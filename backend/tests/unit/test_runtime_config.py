"""运行时配置在缺依赖时的收敛。

容器里没有 chromadb / sentence_transformers 时，后台切 bge 必须被拒绝，
磁盘上旧版本留下的 bge 也不能让服务启动崩掉。
"""

import json
from pathlib import Path

import pytest

from app.core import runtime_config


@pytest.fixture(autouse=True)
def clean_overrides(monkeypatch):
    monkeypatch.setattr(runtime_config, "_overrides", {})
    monkeypatch.setattr(runtime_config, "_RUNTIME_FILE", Path("/tmp/nonexistent-runtime.json"))


def test_set_bge_rejected_without_vector_deps(monkeypatch) -> None:
    monkeypatch.setattr(runtime_config, "vector_deps_available", lambda: False)
    with pytest.raises(ValueError, match="向量检索依赖"):
        runtime_config.set_and_persist("embedding_backend", "bge")
    assert runtime_config.get("embedding_backend") == ""


def test_set_unknown_embedding_backend_rejected() -> None:
    with pytest.raises(ValueError, match="keyword / bge / vector"):
        runtime_config.set_and_persist("embedding_backend", "faiss")


def test_validate_does_not_write_anything(monkeypatch) -> None:
    monkeypatch.setattr(runtime_config, "vector_deps_available", lambda: False)
    with pytest.raises(ValueError, match="向量检索依赖"):
        runtime_config.validate_value("embedding_backend", "bge")
    assert runtime_config.get("embedding_backend") == ""


def test_load_drops_stale_bge_when_deps_missing(monkeypatch, tmp_path) -> None:
    config_file = tmp_path / "runtime_config.json"
    config_file.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "id": "m1",
                        "label": "deepseek",
                        "model": "deepseek-chat",
                        "embedding_backend": "bge",
                    }
                ],
                "active_model_id": "m1",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(runtime_config, "_RUNTIME_FILE", config_file)
    monkeypatch.setattr(runtime_config, "vector_deps_available", lambda: False)

    runtime_config.load_overrides()

    active = runtime_config.active_model()
    assert active["embedding_backend"] == "keyword"
    saved = json.loads(config_file.read_text(encoding="utf-8"))
    assert saved["models"][0]["embedding_backend"] == "keyword"


# ---------- 按 Agent 独立模型端点 ----------


def test_set_agent_stores_only_filled_fields() -> None:
    runtime_config.set_agent("plan", {"model": "doubao-x", "temperature": "0.5", "base_url": ""})
    override = runtime_config.agent_override("plan")
    assert override == {"model": "doubao-x", "temperature": "0.5"}


def test_set_agent_empty_patch_restores_global() -> None:
    runtime_config.set_agent("plan", {"model": "doubao-x"})
    runtime_config.set_agent("plan", {})
    assert runtime_config.agent_override("plan") == {}


def test_validate_agent_patch_rejects_unknown_field() -> None:
    with pytest.raises(ValueError, match="不支持的 Agent 配置项"):
        runtime_config.validate_agent_patch({"system_prompt": "hack"})


def test_validate_agent_patch_checks_temperature_range() -> None:
    with pytest.raises(ValueError, match="0 到 2 之间"):
        runtime_config.validate_agent_patch({"temperature": "9"})
    with pytest.raises(ValueError, match="必须是数字"):
        runtime_config.validate_agent_patch({"temperature": "hot"})


def test_validate_agent_patch_checks_timeout_positive() -> None:
    with pytest.raises(ValueError, match="必须大于 0"):
        runtime_config.validate_agent_patch({"timeout": "0"})


def test_validate_agent_patch_checks_base_url_scheme() -> None:
    with pytest.raises(ValueError, match="http"):
        runtime_config.validate_agent_patch({"base_url": "api.example.com"})


def test_agent_override_survives_reload(tmp_path, monkeypatch) -> None:
    config_file = tmp_path / "runtime_config.json"
    monkeypatch.setattr(runtime_config, "_RUNTIME_FILE", config_file)
    runtime_config.set_agent("risk_assessment", {"model": "doubao-x", "api_key": "k-123"})

    runtime_config._overrides = {}
    runtime_config.load_overrides()

    assert runtime_config.agent_override("risk_assessment") == {"model": "doubao-x", "api_key": "k-123"}