import pytest

from wax.config import load_config


@pytest.fixture
def env_vars(monkeypatch):
    """Set all required env vars."""
    monkeypatch.setenv("WAX_GMAIL", "test@gmail.com")
    monkeypatch.setenv("WAX_OAUTH_TOKEN", "oauth2_4/test_token")
    monkeypatch.setenv("WAX_HEX_KEY", "a" * 64)
    monkeypatch.setenv("WAX_ANDROID_ID", "0000000000000000")


def test_load_config_all_vars(env_vars):
    config = load_config()
    assert config.gmail == "test@gmail.com"
    assert config.oauth_token == "oauth2_4/test_token"
    assert config.hex_key == "a" * 64
    assert config.android_id == "0000000000000000"


def test_load_config_missing_gmail(monkeypatch):
    monkeypatch.delenv("WAX_GMAIL", raising=False)
    with pytest.raises(ValueError, match="WAX_GMAIL is required"):
        load_config()


def test_load_config_missing_oauth_token(monkeypatch):
    monkeypatch.setenv("WAX_GMAIL", "test@gmail.com")
    monkeypatch.delenv("WAX_OAUTH_TOKEN", raising=False)
    with pytest.raises(ValueError, match="WAX_OAUTH_TOKEN is required"):
        load_config()


def test_load_config_invalid_hex_key(monkeypatch):
    monkeypatch.setenv("WAX_GMAIL", "test@gmail.com")
    monkeypatch.setenv("WAX_OAUTH_TOKEN", "token")
    monkeypatch.setenv("WAX_HEX_KEY", "tooshort")
    monkeypatch.setenv("WAX_ANDROID_ID", "0000000000000000")
    with pytest.raises(ValueError, match="64 hex chars"):
        load_config()


def test_load_config_hex_key_with_spaces(env_vars, monkeypatch):
    spaced = " ".join(["aa"] * 32)  # 64 hex chars with spaces
    monkeypatch.setenv("WAX_HEX_KEY", spaced)
    config = load_config()
    assert len(config.hex_key) == 64
    assert " " not in config.hex_key


def test_load_config_custom_data_dir(env_vars, monkeypatch, tmp_path):
    monkeypatch.setenv("WAX_DATA_DIR", str(tmp_path / "custom"))
    config = load_config()
    assert config.data_dir == tmp_path / "custom"
