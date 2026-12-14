from __future__ import annotations

from pathlib import Path

from app.core.config import Settings


def test_defaults():
    s = Settings()
    assert s.database_url == "sqlite:///./data/graveyard.db"
    assert s.github_token is None and s.api_token is None
    assert s.cache_ttl_hours == 24 and s.max_upload_bytes == 1_000_000 and s.max_files == 10
    assert s.scan_concurrency == 2 and s.fetch_concurrency == 8 and s.http_timeout == 15.0
    assert s.max_dependencies == 500 and s.transitive_depth == 2 and s.max_graph_nodes == 400
    assert s.rate_limit_per_min == 10 and s.monitor_poll_seconds == 300
    assert s.osv_enabled is True and s.log_level == "INFO"
    assert Path(s.static_dir).name == "static" and Path(s.static_dir).parent.name == "app"


def test_from_env_parses_values():
    env = {
        "DATABASE_URL": "sqlite:///x.db", "GITHUB_TOKEN": " tok ", "GRAVEYARD_API_TOKEN": "api",
        "GRAVEYARD_CACHE_TTL_HOURS": "6", "GRAVEYARD_MAX_FILES": "3", "GRAVEYARD_OSV_ENABLED": "false",
        "GRAVEYARD_HTTP_TIMEOUT": "2.5", "GRAVEYARD_TRANSITIVE_DEPTH": "0", "GRAVEYARD_LOG_LEVEL": "debug",
        "GRAVEYARD_STATIC_DIR": "/srv/ui",
    }
    s = Settings.from_env(env)
    assert s.database_url == "sqlite:///x.db"
    assert s.github_token == "tok" and s.api_token == "api"
    assert s.cache_ttl_hours == 6 and s.max_files == 3 and s.osv_enabled is False
    assert s.http_timeout == 2.5 and s.transitive_depth == 0 and s.log_level == "DEBUG"
    assert s.static_dir == "/srv/ui"


def test_from_env_ignores_garbage_and_blank():
    s = Settings.from_env({"GRAVEYARD_MAX_FILES": "abc", "GRAVEYARD_SCAN_CONCURRENCY": "0", "GITHUB_TOKEN": "  ",
                           "GRAVEYARD_OSV_ENABLED": "1"})
    assert s.max_files == 10 and s.scan_concurrency == 2 and s.github_token is None and s.osv_enabled is True


def test_from_env_reads_os_environ(monkeypatch):
    monkeypatch.setenv("GRAVEYARD_MAX_DEPENDENCIES", "42")
    assert Settings.from_env().max_dependencies == 42


def test_repr_masks_tokens():
    s = Settings(github_token="ghp_supersecret", api_token="apisecret")
    for text in (repr(s), str(s), f"{s}"):
        assert "ghp_supersecret" not in text and "apisecret" not in text
        assert "***" in text
    assert "github_token=None" in repr(Settings())
