from pathlib import Path

import pytest

from contextstudio.config import Settings, get_settings


def test_default_settings_load_cleanly() -> None:
    settings = Settings()
    assert settings.app.port == 8080
    assert settings.auth.provider == "disabled"
    assert settings.embeddings.dimensions == 384


def test_yaml_and_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "custom.yaml"
    cfg_file.write_text(
        "app:\n  port: 9090\nauth:\n  provider: local\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CONTEXTSTUDIO_CONFIG_PATH", str(cfg_file))
    monkeypatch.setenv("CONTEXTSTUDIO_APP__MAX_UPLOAD_MB", "100")

    settings = get_settings()
    assert settings.app.port == 9090
    assert settings.auth.provider == "local"
    assert settings.app.max_upload_mb == 100
