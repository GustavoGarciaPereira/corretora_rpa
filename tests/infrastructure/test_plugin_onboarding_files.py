from __future__ import annotations

from pathlib import Path

import pytest

from corretor.infrastructure.plugins import (
    default_script_dirs,
    inspect_plugin_dir,
    onboarding_report_for,
    scaffold_plugin,
    template_dir,
)


def test_template_existe() -> None:
    assert (template_dir() / "manifest.yaml").is_file()


def test_scaffold_cria_plugin_valido_e_recusa_sobrescrever(tmp_path: Path) -> None:
    target = tmp_path / "porto"

    created = scaffold_plugin(target, "porto", "Porto Seguro")

    assert {path.name for path in created} == {
        "manifest.yaml",
        "plugin.py",
        "adapter.py",
        "README.md",
    }
    assert "class PortoAdapter" in (target / "adapter.py").read_text(encoding="utf-8")
    assert "PortoAdapter" in (target / "plugin.py").read_text(encoding="utf-8")
    report = onboarding_report_for(target, scripts_dirs=default_script_dirs())
    assert report.ready
    assert not report.auto_ready  # status discovery ainda gera aviso

    with pytest.raises(FileExistsError):
        scaffold_plugin(target, "porto", "Porto Seguro")


def test_scaffold_com_sessao_aponta_login_pendente(tmp_path: Path) -> None:
    target = tmp_path / "sul-america"

    scaffold_plugin(target, "sul-america", "SulAmérica", requires_session=True)

    report = onboarding_report_for(target, scripts_dirs=default_script_dirs())
    assert not report.ready
    session = next(check for check in report.checks if check.key == "session")
    assert "login_url" in session.detail
    assert "state_path" not in session.detail
    credentials = next(check for check in report.checks if check.key == "session_credentials")
    assert credentials.status == "ok"


def test_scaffold_rejeita_slug_invalido(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        scaffold_plugin(tmp_path / "x", "Slug Inválido", "X")


def test_inspect_detecta_import_proibido_e_fetch_ausente(tmp_path: Path) -> None:
    target = tmp_path / "ruim"
    target.mkdir()
    (target / "manifest.yaml").write_text(
        "\n".join(
            [
                "slug: ruim",
                "name: Ruim",
                "version: 0.1.0",
                "capabilities:",
                "  - read_only",
            ]
        ),
        encoding="utf-8",
    )
    (target / "plugin.py").write_text(
        "\n".join(
            [
                "from corretor.infrastructure.config import Settings",
                "",
                "def create_adapter(manifest, context):",
                "    return object()",
            ]
        ),
        encoding="utf-8",
    )

    facts = inspect_plugin_dir(target)
    assert facts.forbidden_imports == ("corretor.infrastructure.config",)
    assert facts.fetch_pending is False
    report = onboarding_report_for(target)
    assert {"imports", "contract"} <= {check.key for check in report.blockers}


def test_inspect_manifesto_invalido_nao_quebra(tmp_path: Path) -> None:
    (tmp_path / "manifest.yaml").write_text("slug: X\nname: ''\n", encoding="utf-8")

    facts = inspect_plugin_dir(tmp_path)

    assert facts.manifest_error
    assert onboarding_report_for(tmp_path).blockers


def test_scripts_encontrados_no_diretorio_de_scripts(tmp_path: Path) -> None:
    target = tmp_path / "porto"
    target.mkdir()
    (target / "manifest.yaml").write_text(
        "\n".join(
            [
                "slug: porto",
                "name: Porto",
                "version: 0.1.0",
                "capabilities: [read_only]",
                "requires_session: true",
                "session:",
                "  state_path: data/sessions/porto.json",
                "  login_url: https://porto.example/login",
                "  renewal_script: renew_porto.py",
            ]
        ),
        encoding="utf-8",
    )
    scripts = tmp_path / "tools"
    scripts.mkdir()

    sem_script = inspect_plugin_dir(target, scripts_dirs=[scripts])
    assert sem_script.missing_scripts == ("renew_porto.py",)

    (scripts / "renew_porto.py").write_text("# script\n", encoding="utf-8")
    com_script = inspect_plugin_dir(target, scripts_dirs=[scripts])
    assert com_script.missing_scripts == ()
