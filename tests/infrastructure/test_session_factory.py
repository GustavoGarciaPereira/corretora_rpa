from __future__ import annotations

from pathlib import Path

from corretor.infrastructure.config import Settings
from corretor.infrastructure.container import Container
from corretor.infrastructure.session_factory import resolve_renewal_profile


def _write_plugin(root: Path, slug: str, *, state_path: str) -> None:
    plugin_dir = root / slug
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "manifest.yaml").write_text(
        "\n".join(
            [
                f"slug: {slug}",
                "name: Seguradora Porto",
                "version: 0.1.0",
                "mode: python",
                "status: discovery",
                "capabilities:",
                "  - read_only",
                "requires_session: true",
                "session:",
                f"  state_path: {state_path}",
                "  login_url: https://porto.example/login",
                "  renewal_script: renew_porto.py",
                "  auto_login_script: auto_login_porto.py",
                "  worker_markers:",
                "    - auto_login_porto.py",
                "    - renew_porto.py",
                "  credential_provider: generic",
                "  credential_source: keyring",
                "  credential_env_keys:",
                "    - PORTO_LOGIN",
                "    - PORTO_PASSWORD",
                "  keyring_service: corretor-rpa",
                "  keyring_username: porto-login",
                "  manual_command: uv run python -m porto --login",
                "  manual_hint: Abra o portal da Porto e faça o login.",
                "config:",
                "  porto_timeout_ms: 1234",
                "  porto_state_path: data/sessions/porto.json",
                "secret_config:",
                "  - porto_password",
            ]
        ),
        encoding="utf-8",
    )
    (plugin_dir / "plugin.py").write_text(
        "\n".join(
            [
                "class DummyAdapter:",
                "    def __init__(self, manifest):",
                "        self.manifest = manifest",
                "",
                "    def fetch_pending(self):",
                "        return []",
                "",
                "def create_adapter(manifest, context):",
                "    return DummyAdapter(manifest)",
            ]
        ),
        encoding="utf-8",
    )


def test_plugin_novo_declara_sessao_sem_hardcode_no_nucleo(tmp_path, monkeypatch) -> None:
    _write_plugin(tmp_path, "porto", state_path="data/sessions/porto.json")
    state = tmp_path / "porto-state.json"
    monkeypatch.setenv("PORTO_STATE_PATH", str(state))
    monkeypatch.setenv("PORTO_LOGIN_URL", "https://porto.example/entrar")
    monkeypatch.setenv("PORTO_AUTO_LOGIN_ENABLED", "true")
    monkeypatch.setenv("PORTO_AUTO_LOGIN_TIMEOUT_S", "45")
    monkeypatch.setenv("PORTO_AUTO_LOGIN_COOLDOWN_S", "90")
    monkeypatch.setenv("PORTO_TIMEOUT_MS", "4444")
    monkeypatch.setenv("PORTO_PASSWORD", "segredo-porto")

    settings = Settings(
        _env_file=None,
        plugin_paths=str(tmp_path),
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        evidence_dir=tmp_path / "evidence",
        discovery_dir=tmp_path / "discovery",
        backup_dir=tmp_path / "backups",
    )
    container = Container(settings)

    manifest = next(item for item in container.plugins.manifests() if item.slug == "porto")
    profile = resolve_renewal_profile(settings, manifest)
    assert profile.state_path == state
    assert profile.login_url == "https://porto.example/entrar"
    assert profile.auto_login_enabled is True
    assert profile.auto_login_timeout_s == 45
    assert profile.auto_login_cooldown_s == 90
    assert profile.worker_markers == ("auto_login_porto.py", "renew_porto.py")
    assert profile.manual_command == "uv run python -m porto --login"
    assert profile.manual_hint == "Abra o portal da Porto e faça o login."

    from corretor.infrastructure.plugin_config import build_plugin_context

    plugin_context = build_plugin_context(settings, [manifest]).settings
    assert plugin_context["porto_timeout_ms"] == 4444
    assert plugin_context["porto_state_path"] == str(state)
    assert plugin_context["porto_password"].get_secret_value() == "segredo-porto"

    manager = container.renewals["porto"]
    assert manager.state_path == state
    assert manager.result_path == state.parent / "porto-renewal.json"
    assert container.session_state_path("porto") == state
    assert manager.manual_command == "uv run python -m porto --login"
    assert manager.settings is settings
