import pytest

from taas_mcp.config import Config, ConfigError


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("TREAD_MCP_TOKEN", "tok")
    monkeypatch.delenv("TREAD_READONLY", raising=False)
    monkeypatch.delenv("TREAD_TIMEOUT", raising=False)
    return monkeypatch


def test_valid_url_is_normalized(env):
    env.setenv("TREAD_URL", " https://app.tread.fi/ ")
    assert Config.from_env().base_url == "https://app.tread.fi"


@pytest.mark.parametrize(
    "url", ["http://h:abc", "app.tread.fi", "ftp://app.tread.fi", "https://"]
)
def test_invalid_url_is_a_config_error(env, url):
    env.setenv("TREAD_URL", url)
    with pytest.raises(ConfigError, match="TREAD_URL"):
        Config.from_env()
