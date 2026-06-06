from pathlib import Path

import pytest

from mini_agent.settings import Config


def _write_config(path: Path, *, api_key: str | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        'api_base: "https://api.openai.com/v1"',
        'model: "test-model"',
        'provider: "openai"',
    ]
    if api_key is not None:
        lines.insert(0, f'api_key: "{api_key}"')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_default_config_path_prefers_configs_deepseek_over_legacy_local_config(tmp_path, monkeypatch):
    project = tmp_path / "project"
    user_home = tmp_path / "home"
    local_config = project / "mini_agent" / "config" / "config.yaml"
    user_config = user_home / ".mini-agent" / "config" / "config.yaml"
    model_config = project / "configs" / "deepseek.yaml"
    _write_config(local_config, api_key=None)
    _write_config(user_config, api_key="test-key")
    _write_config(model_config, api_key="model-key")

    monkeypatch.chdir(project)
    monkeypatch.setattr(Path, "home", lambda: user_home)
    monkeypatch.delenv("MINI_AGENT_CONFIG", raising=False)

    assert Config.get_default_config_path() == model_config
    assert Config.load().llm.api_key == "model-key"


def test_default_config_path_uses_mini_agent_config_env(tmp_path, monkeypatch):
    project = tmp_path / "project"
    env_config = tmp_path / "custom.yaml"
    model_config = project / "configs" / "deepseek.yaml"
    _write_config(env_config, api_key="env-key")
    _write_config(model_config, api_key="model-key")

    monkeypatch.chdir(project)
    monkeypatch.setenv("MINI_AGENT_CONFIG", str(env_config))

    assert Config.get_default_config_path() == env_config
    assert Config.load().llm.api_key == "env-key"


def test_explicit_config_path_still_rejects_missing_api_key(tmp_path):
    config = tmp_path / "config.yaml"
    _write_config(config, api_key=None)

    with pytest.raises(ValueError, match="api_key"):
        Config.from_yaml(config)
