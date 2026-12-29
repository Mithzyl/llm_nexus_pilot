"""Verify deployment secret generation and rendered network isolation with synthetic files."""

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "deployment_initialize", ROOT / "deployments/production/initialize.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def read_environment(file):
    """Read generated synthetic environment values without executing shell expansion."""
    return dict(line.split("=", 1) for line in file.read_text().splitlines())


def test_generated_config_is_private_separate_and_not_overwritten(tmp_path):
    """Generate usable separate credentials, canonicalize HTTPS and preserve existing config."""
    directory = tmp_path / "config"
    MODULE.initialize(directory, "https://CHAT.example.test:443", tmp_path / "tls", "test")
    api = read_environment(directory / "api.env")
    web = read_environment(directory / "web.env")
    assert api["NEXUSPILOT_AUTHENTICATION_ALLOWED_ORIGINS"] == "https://chat.example.test"
    assert api["NEXUSPILOT_API_KEY"] == web["NEXUSPILOT_API_KEY"]
    assert set(web) == {"NEXUSPILOT_API_KEY", "NEXUSPILOT_API_URL"}
    for file in directory.iterdir():
        assert file.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        MODULE.initialize(directory, "https://chat.example.test", tmp_path / "tls", "test")
    assert read_environment(directory / "api.env") == api


@pytest.mark.parametrize(
    "origin",
    [
        "http://chat.example.test",
        "https://user:pass@chat.example.test",
        "https://chat.example.test/path",
        "https://chat.example.test:bad",
        "https://chat.example.test;bad",
    ],
)
def test_initializer_rejects_unsafe_origin_before_writing(tmp_path, origin):
    """Reject config-injection and invalid origins before any credential files are created."""
    with pytest.raises(ValueError):
        MODULE.initialize(tmp_path / "config", origin, tmp_path / "tls", "test")
    assert not (tmp_path / "config").exists()


@pytest.mark.skipif(
    shutil.which("docker") is None, reason="Docker Compose required for rendered config"
)
def test_production_compose_only_publishes_ingress(tmp_path):
    """Check public ingress isolation and keep reset-only mail settings on the API."""
    directory = tmp_path / "config"
    MODULE.initialize(directory, "https://chat.example.test", tmp_path / "tls", "test")
    MODULE.write_environment(directory / "nginx-domain.env", {"NEXUS_API_HOST": "api.example.test"})
    origins = "https://chat.example.test,https://nexus.example.test"
    MODULE.write_environment(
        directory / "workspace-origins.env", {"NEXUSPILOT_AUTHENTICATION_ALLOWED_ORIGINS": origins}
    )
    recovery = {
        "NEXUSPILOT_REGISTRATION_ENABLED": "false",
        "NEXUSPILOT_PASSWORD_RESET_ENABLED": "true",
        "NEXUSPILOT_REGISTRATION_SMTP_PASSWORD": "test-only-sender",
        "NEXUSPILOT_REGISTRATION_VERIFICATION_KEY": "test-only-verifier",
    }
    MODULE.write_environment(directory / "password-recovery.env", recovery)
    environment = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {"DEPLOY_CONFIG_DIR", "RELEASE_TAG", "TLS_CERTS_DIR", "NEXUS_HOST", "PUBLIC_ORIGIN"}
    }
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(directory / ".env"),
            "-f",
            str(ROOT / "deployments/compose/docker-compose.production.yml"),
            "--profile",
            "operations",
            "--profile",
            "worker",
            "config",
            "--format",
            "json",
        ],
        env=environment,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, "Compose failed to parse generated configuration"
    config = json.loads(result.stdout)
    services = config["services"]
    api_env = services["api"]["environment"]
    for name, value in recovery.items():
        assert api_env.get(name) == value, name
    for service in ("worker", "web", "migrate", "nginx"):
        assert not (recovery.keys() & services[service].get("environment", {}).keys())
    assert config["networks"]["workspace"]["internal"] is True
    assert set(services["web"]["networks"]) == {"edge", "workspace"}
    assert {name for name, s in services.items() if "workspace" in s["networks"]} == {"api", "web"}
    assert urlsplit(services["web"]["environment"]["NEXUSPILOT_API_URL"]).hostname == "api"
    assert services["api"]["environment"]["NEXUSPILOT_AUTHENTICATION_ALLOWED_ORIGINS"] == origins
    assert config["networks"]["standard_api"]["internal"] is True
    assert set(services["nginx"]["networks"]) == {"edge", "standard_api"}
    assert {
        name for name, service in services.items() if "standard_api" in service["networks"]
    } == {"nginx", "api"}
    assert "nexus-standard-api" in services["api"]["networks"]["standard_api"]["aliases"]
    nginx = services["nginx"]
    assert nginx["environment"]["NEXUS_API_HOST"] == "api.example.test"
    assert nginx["environment"]["NEXUS_HOST"] == "chat.example.test"
    assert "NEXUS_API_HOST" not in services["web"]["environment"]
    assert any(
        volume["target"] == "/var/www/acme"
        and Path(volume["source"]) == directory / "acme-webroot"
        and volume["read_only"]
        for volume in nginx["volumes"]
    )
    mysql_probe = services["mysql"]["healthcheck"]["test"][1]
    assert "--protocol=TCP" in mysql_probe
    assert "SELECT 1" in mysql_probe
    assert services["minio"]["image"].startswith(
        "coollabsio/minio:RELEASE.2025-10-15T17-29-55Z@sha256:"
    )
    assert len(services["minio"]["image"].split("@sha256:")[1]) == 64
    assert services["minio"]["healthcheck"]["test"] == [
        "CMD",
        "/bin/sh",
        "/etc/nexus/minio-healthcheck.sh",
    ]
    assert any(
        mount["target"] == "/etc/nexus/minio-healthcheck.sh" and mount["read_only"]
        for mount in services["minio"]["volumes"]
    )
    assert [name for name, config in services.items() if config.get("ports")] == ["nginx"]
    assert services["migrate"]["command"] == ["alembic", "upgrade", "head"]
    assert "alembic" not in services["api"]["command"]
    assert (
        services["api"]["environment"]["NEXUSPILOT_API_KEY"]
        == services["web"]["environment"]["NEXUSPILOT_API_KEY"]
    )
    assert (
        services["api"]["environment"]["NEXUSPILOT_DATABASE_URL"]
        != services["migrate"]["environment"]["NEXUSPILOT_DATABASE_URL"]
    )


def test_mysql_initializer_does_not_change_parent_shell_options():
    """Source the init hook like MySQL does and preserve the entrypoint's shell options."""
    result = subprocess.run(
        [
            "bash",
            "-c",
            'mysql() { :; }; before="$-"; source "$1"; test "$before" = "$-"',
            "test-init",
            str(ROOT / "deployments/production/mysql-app-user.sh"),
        ],
        env={**os.environ, "MYSQL_APP_PASSWORD": "a" * 64, "MYSQL_ROOT_PASSWORD": "test-only"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, "Sourced init hook changed parent shell options"
