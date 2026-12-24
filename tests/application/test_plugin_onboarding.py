from __future__ import annotations

from corretor.application.logic import (
    CHECK_FAIL,
    CHECK_OK,
    CHECK_WARN,
    PluginFacts,
    build_onboarding_report,
)


def _keys(items) -> set[str]:
    return {item.key for item in items}


def test_plugin_simples_pronto_para_producao() -> None:
    report = build_onboarding_report(PluginFacts(slug="demo", name="Demo", status="ready"))

    assert report.ready
    assert report.auto_ready
    assert report.blockers == ()
    assert all(check.status == CHECK_OK for check in report.checks)


def test_manifesto_invalido_bloqueia() -> None:
    report = build_onboarding_report(
        PluginFacts(slug="x", name="X", manifest_error="slug inválido: 'X'")
    )

    assert not report.ready
    assert "manifest" in _keys(report.blockers)


def test_falha_de_carga_import_proibido_e_contrato_bloqueiam() -> None:
    report = build_onboarding_report(
        PluginFacts(
            slug="porto",
            name="Porto",
            load_error="ImportError: playwright",
            forbidden_imports=("corretor.infrastructure.config",),
            fetch_pending=False,
        )
    )

    assert {"load", "contract", "imports"} <= _keys(report.blockers)
    contract = next(check for check in report.checks if check.key == "contract")
    assert "fetch_pending()" in contract.detail
    assert contract.status == CHECK_FAIL


def test_sessao_incompleta_lista_o_que_falta() -> None:
    report = build_onboarding_report(PluginFacts(slug="porto", name="Porto", requires_session=True))

    session_check = next(check for check in report.checks if check.key == "session")
    assert session_check.status == CHECK_FAIL
    assert "state_path" in session_check.detail
    assert "login_url" in session_check.detail
    scripts_check = next(check for check in report.checks if check.key == "session_scripts")
    assert scripts_check.status == CHECK_OK


def test_credenciais_env_exigem_variaveis() -> None:
    facts = PluginFacts(
        slug="porto",
        name="Porto",
        requires_session=True,
        session_state_path="data/sessions/porto.json",
        session_login_url="https://porto.example/login",
        session_credential_source="env",
    )

    report = build_onboarding_report(facts)

    assert "session_credentials" in _keys(report.blockers)


def test_scripts_declarados_precisam_existir() -> None:
    facts = PluginFacts(
        slug="porto",
        name="Porto",
        requires_session=True,
        session_state_path="data/sessions/porto.json",
        session_login_url="https://porto.example/login",
        session_renewal_script="renew_porto.py",
        missing_scripts=("renew_porto.py",),
    )

    report = build_onboarding_report(facts)

    assert "session_scripts" in _keys(report.blockers)


def test_auto_login_sem_script_bloqueia() -> None:
    facts = PluginFacts(
        slug="porto",
        name="Porto",
        requires_session=True,
        session_state_path="data/sessions/porto.json",
        session_login_url="https://porto.example/login",
        session_auto_login_enabled=True,
    )

    report = build_onboarding_report(facts)

    assert "session_auto_login" in _keys(report.blockers)


def test_segredo_com_valor_padrao_bloqueia() -> None:
    report = build_onboarding_report(
        PluginFacts(
            slug="porto",
            name="Porto",
            config_keys=("porto_password", "porto_timeout_ms"),
            secret_config=("porto_password",),
            secrets_with_default=("porto_password",),
        )
    )

    assert "secrets" in _keys(report.blockers)


def test_segredo_nulo_no_config_nao_bloqueia() -> None:
    report = build_onboarding_report(
        PluginFacts(
            slug="porto",
            name="Porto",
            config_keys=("porto_password",),
            secret_config=("porto_password",),
        )
    )

    assert report.ready


def test_discovery_gera_aviso_sem_bloqueio() -> None:
    report = build_onboarding_report(PluginFacts(slug="porto", name="Porto"))

    assert report.ready
    assert not report.auto_ready
    status_check = next(check for check in report.checks if check.key == "status")
    assert status_check.status == CHECK_WARN
    assert "ready" in status_check.hint


def test_receita_valida_cumpre_contrato_sem_plugin_py() -> None:
    report = build_onboarding_report(
        PluginFacts(
            slug="porto",
            name="Porto",
            mode="recipe",
            plugin_module=False,
            create_adapter=False,
            fetch_pending=False,
            recipe_file=True,
        )
    )

    assert report.ready
    contract = next(check for check in report.checks if check.key == "contract")
    assert contract.status == CHECK_OK


def test_receita_invalida_bloqueia_contrato() -> None:
    report = build_onboarding_report(
        PluginFacts(
            slug="porto",
            name="Porto",
            mode="recipe",
            plugin_module=False,
            create_adapter=False,
            fetch_pending=False,
            recipe_file=True,
            recipe_error="recipe.yaml inválido: versão",
        )
    )

    assert "contract" in _keys(report.blockers)
    contract = next(check for check in report.checks if check.key == "contract")
    assert "recipe.yaml inválido" in contract.detail


def test_disabled_gera_aviso() -> None:
    report = build_onboarding_report(PluginFacts(slug="demo", name="Demo", status="disabled"))

    assert report.ready
    assert not report.auto_ready
    assert "status" in _keys(report.warnings)
