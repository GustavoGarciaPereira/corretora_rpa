from __future__ import annotations

from dataclasses import dataclass

CHECK_OK = "ok"
CHECK_WARN = "warn"
CHECK_FAIL = "fail"

CREDENTIAL_SOURCES: tuple[str, ...] = ("keyring", "env")


@dataclass(frozen=True, slots=True)
class OnboardingCheck:
    key: str
    label: str
    status: str = CHECK_OK
    detail: str = ""
    hint: str = ""


@dataclass(frozen=True, slots=True)
class PluginFacts:
    """Retrato de um plugin coletado do disco, sem IO nesta camada."""

    slug: str
    name: str = ""
    status: str = "discovery"
    mode: str = "python"
    requires_session: bool = False
    read_only: bool = True
    manifest_error: str = ""
    load_error: str = ""
    plugin_module: bool = True
    create_adapter: bool = True
    fetch_pending: bool = True
    recipe_file: bool = False
    recipe_error: str = ""
    forbidden_imports: tuple[str, ...] = ()
    session_state_path: str = ""
    session_login_url: str = ""
    session_renewal_script: str = ""
    session_auto_login_script: str = ""
    session_worker_markers: tuple[str, ...] = ()
    session_credential_source: str = "keyring"
    session_credential_env_keys: tuple[str, ...] = ()
    session_auto_login_enabled: bool = False
    missing_scripts: tuple[str, ...] = ()
    config_keys: tuple[str, ...] = ()
    secret_config: tuple[str, ...] = ()
    secrets_with_default: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class OnboardingReport:
    slug: str
    name: str
    status: str
    checks: tuple[OnboardingCheck, ...]

    @property
    def blockers(self) -> tuple[OnboardingCheck, ...]:
        return tuple(check for check in self.checks if check.status == CHECK_FAIL)

    @property
    def warnings(self) -> tuple[OnboardingCheck, ...]:
        return tuple(check for check in self.checks if check.status == CHECK_WARN)

    @property
    def ready(self) -> bool:
        return not self.blockers

    @property
    def auto_ready(self) -> bool:
        return self.ready and self.status == "ready"


def _check(key: str, label: str, ok: bool, detail: str = "", hint: str = "") -> OnboardingCheck:
    return OnboardingCheck(
        key=key,
        label=label,
        status=CHECK_OK if ok else CHECK_FAIL,
        detail="" if ok else detail,
        hint="" if ok else hint,
    )


def _session_checks(facts: PluginFacts) -> list[OnboardingCheck]:
    if not facts.requires_session:
        return []

    checks: list[OnboardingCheck] = []
    missing = [
        name
        for name, value in (
            ("state_path", facts.session_state_path),
            ("login_url", facts.session_login_url),
        )
        if not value.strip()
    ]
    checks.append(
        _check(
            "session",
            "Sessão declarada",
            not missing,
            detail="faltam: " + ", ".join(missing) if missing else "",
            hint="Declare `session.state_path` e `session.login_url` no manifest.yaml.",
        )
    )

    checks.append(
        _check(
            "session_scripts",
            "Scripts de renovação disponíveis",
            not facts.missing_scripts,
            detail=(
                "não encontrados: " + ", ".join(facts.missing_scripts)
                if facts.missing_scripts
                else ""
            ),
            hint=(
                "Coloque os scripts em `corretor/embedded_tools/` (ou `tools/`) e "
                "declare em `session.renewal_script`/`session.auto_login_script`."
            ),
        )
    )

    source = facts.session_credential_source.strip().lower()
    credentials_ok = source in CREDENTIAL_SOURCES and (
        source != "env" or bool(facts.session_credential_env_keys)
    )
    if source not in CREDENTIAL_SOURCES:
        credentials_detail = f"fonte desconhecida: {facts.session_credential_source}"
    else:
        credentials_detail = "fonte 'env' sem `session.credential_env_keys`"
    checks.append(
        _check(
            "session_credentials",
            "Credenciais no cofre ou no ambiente",
            credentials_ok,
            detail=credentials_detail,
            hint=(
                "Use `credential_source: keyring` (recomendado) ou declare "
                "`credential_env_keys` com as variáveis do portal."
            ),
        )
    )

    if facts.session_auto_login_enabled:
        checks.append(
            _check(
                "session_auto_login",
                "Login automático configurado",
                bool(facts.session_auto_login_script),
                detail="`session.auto_login_enabled` sem `auto_login_script`",
                hint=(
                    "Declare `session.auto_login_script` ou desligue o login "
                    "automático e use renovação manual."
                ),
            )
        )
    return checks


def build_onboarding_report(facts: PluginFacts) -> OnboardingReport:
    checks: list[OnboardingCheck] = []

    checks.append(
        _check(
            "manifest",
            "Manifesto válido",
            not facts.manifest_error,
            detail=facts.manifest_error,
            hint=("Corrija `manifest.yaml`: slug, name, version, mode, status e capabilities."),
        )
    )
    if facts.load_error:
        checks.append(
            _check(
                "load",
                "Plugin carrega sem erro",
                False,
                detail=facts.load_error,
                hint="Corrija o import/create_adapter e rode `corretor plugin check <slug>`.",
            )
        )
    if facts.mode == "recipe":
        checks.append(
            _check(
                "contract",
                "Receita declarativa válida",
                facts.recipe_file and not facts.recipe_error,
                detail=(
                    facts.recipe_error
                    if facts.recipe_error
                    else ("" if facts.recipe_file else "recipe.yaml ausente")
                ),
                hint=(
                    "Declare `recipe.yaml` seguindo `docs/RECEITAS.md` e rode "
                    "`corretor plugin check <slug>`."
                ),
            )
        )
    else:
        checks.append(
            _check(
                "contract",
                "Contrato do adapter",
                facts.plugin_module and facts.create_adapter and facts.fetch_pending,
                detail=(
                    "faltando: "
                    + ", ".join(
                        label
                        for label, present in (
                            ("plugin.py", facts.plugin_module),
                            ("create_adapter()", facts.create_adapter),
                            ("fetch_pending()", facts.fetch_pending),
                        )
                        if not present
                    )
                ),
                hint=(
                    "`plugin.py` deve expor `create_adapter(manifest, context)` e o "
                    "adapter `fetch_pending()`."
                ),
            )
        )
    checks.append(
        _check(
            "read_only",
            "Somente leitura",
            facts.read_only,
            detail="capability 'read_only' ausente",
            hint="Declare `capabilities: [read_only]` no manifesto.",
        )
    )
    checks.append(
        _check(
            "imports",
            "Sem dependência do núcleo",
            not facts.forbidden_imports,
            detail="importa: " + ", ".join(facts.forbidden_imports),
            hint=(
                "O plugin importa apenas `corretor.domain`; infraestrutura e "
                "interface ficam fora do plugin."
            ),
        )
    )
    checks.extend(_session_checks(facts))

    if facts.secrets_with_default:
        checks.append(
            _check(
                "secrets",
                "Segredos sem valor padrão",
                False,
                detail="valor padrão em `config`: " + ", ".join(facts.secrets_with_default),
                hint=(
                    "Remova o valor padrão dessas chaves em `config` e mantenha só "
                    "`null`/vazio (elas vêm de `secret_config`/keyring/env)."
                ),
            )
        )
    if facts.config_keys:
        checks.append(
            OnboardingCheck(
                key="config",
                label="Configuração declarada",
                detail=f"{len(facts.config_keys)} chave(s)",
            )
        )
    if facts.secret_config:
        checks.append(
            OnboardingCheck(
                key="secret_config",
                label="Segredos declarados",
                detail=f"{len(facts.secret_config)} chave(s)",
            )
        )

    if facts.status == "ready":
        checks.append(OnboardingCheck(key="status", label="Disponível para coleta automática"))
    elif facts.status == "disabled":
        checks.append(
            OnboardingCheck(
                key="status",
                label="Plugin desativado",
                status=CHECK_WARN,
                hint="Mude `status` para `discovery` ou `ready` quando quiser coletar.",
            )
        )
    else:
        checks.append(
            OnboardingCheck(
                key="status",
                label="Em homologação",
                status=CHECK_WARN,
                hint=(
                    "Valide coletas reais `SUCCESS` e mude `status` para `ready` "
                    "para entrar na coleta automática."
                ),
            )
        )

    return OnboardingReport(
        slug=facts.slug,
        name=facts.name,
        status=facts.status,
        checks=tuple(checks),
    )
