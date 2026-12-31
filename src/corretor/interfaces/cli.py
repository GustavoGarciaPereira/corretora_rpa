from __future__ import annotations

import argparse
import getpass
from pathlib import Path
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler

import corretor
from corretor.application.logic import (
    CHECK_FAIL,
    CHECK_OK,
    CHECK_WARN,
    OnboardingReport,
)
from corretor.infrastructure.config import Settings
from corretor.infrastructure.container import Container
from corretor.infrastructure.credentials import (
    CredentialsError,
    clear_credentials_for_profile,
    resolve_credentials_for_profile,
    store_credentials_for_profile,
)
from corretor.infrastructure.logging import configure_logging
from corretor.infrastructure.operator_auth import (
    clear_operator_credentials,
    generate_operator_credentials,
    resolve_operator_credentials,
    store_operator_credentials,
)
from corretor.infrastructure.plugin_config import manifest_for_slug
from corretor.infrastructure.plugins import (
    PluginRegistry,
    default_script_dirs,
    onboarding_report_for,
    scaffold_plugin,
)
from corretor.infrastructure.scheduling import daily_collection_trigger
from corretor.infrastructure.session_factory import resolve_renewal_profile


def _configure_logging(level: str, log_format: str = "json") -> None:
    configure_logging(level, log_format)


def _print_outcomes(outcomes) -> bool:
    ok = True
    for outcome in outcomes:
        if outcome.partial:
            marker = "PARCIAL"
        elif outcome.ok:
            marker = "OK"
        else:
            marker = "FALHA"
        if not outcome.ok:
            ok = False
        print(
            f"[{marker}] {outcome.insurer_name}: {outcome.status.label} "
            f"itens={outcome.items_found} novas={outcome.new_count} "
            f"resolvidas={outcome.resolved_count}"
        )
        if outcome.error:
            print(f"        erro: {outcome.error}")
    return ok


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="corretor")
    parser.add_argument("--log-level", default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="cria as tabelas")
    sub.add_parser("seed", help="cria a seguradora demo e coleta dados fictícios")

    collect = sub.add_parser("collect", help="executa a coleta")
    collect.add_argument("slug", nargs="?", default="all", help="slug da seguradora ou 'all'")

    sub.add_parser("mark-overdue", help="marca pendências abertas vencidas")
    sub.add_parser(
        "purge-evidence",
        help="remove evidências e dados antigos além da retenção configurada",
    )
    sub.add_parser(
        "purge-data",
        help="remove eventos/execuções e pendências fechadas antigas do banco",
    )
    backup = sub.add_parser("backup", help="gera uma cópia de segurança do banco SQLite")
    backup.add_argument(
        "destination",
        nargs="?",
        default=None,
        help="arquivo de destino (padrão: diretório de backups configurado)",
    )
    sub.add_parser("plugins", help="lista plugins carregados e erros")
    sub.add_parser("scheduler", help="roda o agendador diário em primeiro plano")

    credentials = sub.add_parser("credentials", help="gerencia credenciais no cofre/keyring")
    credentials.add_argument("action", choices=["set", "status", "clear"])
    credentials.add_argument("portal")

    auth = sub.add_parser("auth", help="gerencia o login do operador do painel")
    auth_sub = auth.add_subparsers(dest="auth_command", required=True)
    auth_set = auth_sub.add_parser(
        "set-password", help="gera hash/segredo e salva a credencial no keyring"
    )
    auth_set.add_argument("--username", default=None)
    auth_env = auth_sub.add_parser(
        "generate-env", help="gera AUTH_USERNAME/AUTH_PASSWORD_HASH/AUTH_SESSION_SECRET para o .env"
    )
    auth_env.add_argument("--username", default=None)
    auth_sub.add_parser("status", help="mostra se as credenciais do operador estão configuradas")
    auth_sub.add_parser("clear", help="remove as credenciais do operador do keyring")

    plugin = sub.add_parser("plugin", help="cria e valida plugins de seguradora")
    plugin_sub = plugin.add_subparsers(dest="plugin_command", required=True)
    plugin_new = plugin_sub.add_parser("new", help="cria um plugin a partir do modelo")
    plugin_new.add_argument("slug")
    plugin_new.add_argument("--name", required=True)
    plugin_new.add_argument(
        "--session", action="store_true", help="declara sessão/login no manifesto"
    )
    plugin_new.add_argument("--dir", default=None, help="diretório de plugins de destino")
    plugin_check = plugin_sub.add_parser("check", help="valida a prontidão de um plugin")
    plugin_check.add_argument("slug", nargs="?", default="all")
    plugin_check.add_argument("--path", default=None, help="diretório do plugin no disco")
    return parser


def _credentials(settings: Settings, action: str, portal: str) -> int:
    manifest = manifest_for_slug(settings, portal)
    if manifest is None or manifest.session is None:
        print("portal não suportado")
        return 2
    profile = resolve_renewal_profile(settings, manifest)
    try:
        if action == "set":
            if profile.credential_source != "keyring":
                print(
                    f"aviso: a fonte de credenciais de {portal} não é 'keyring'; "
                    "o login automático usará as variáveis de ambiente."
                )
            if profile.credential_two_step:
                login = input("CNPJ/login da corretora (primeira página): ").strip()
                user = input("CPF do usuário (segunda página; Enter para usar o CNPJ): ").strip()
            else:
                login = input("Usuário/login do portal: ").strip()
                user = login
            password = getpass.getpass("Senha do portal: ")
            confirmation = getpass.getpass("Confirme a senha: ")
            if password != confirmation:
                print("senhas não conferem")
                return 2
            store_credentials_for_profile(settings, profile, login, user or login, password)
            print("credenciais salvas no keyring")
            return 0
        if action == "status":
            resolve_credentials_for_profile(settings, profile)
            print("credenciais configuradas")
            return 0
        if action == "clear":
            clear_credentials_for_profile(settings, profile)
            print("credenciais removidas")
            return 0
    except CredentialsError as exc:
        print(f"credenciais: {exc}")
        return 1
    return 2


def _prompt_operator_password() -> str | None:
    password = getpass.getpass("Senha do operador do painel: ")
    confirmation = getpass.getpass("Confirme a senha: ")
    if password != confirmation:
        print("senhas não conferem")
        return None
    return password


def _auth(settings: Settings, args: argparse.Namespace) -> int:
    try:
        if args.auth_command == "status":
            credentials = resolve_operator_credentials(settings)
            print(
                f"credenciais do operador configuradas "
                f"(usuário: {credentials.username}, fonte: {settings.auth_credential_source})"
            )
            return 0
        if args.auth_command == "clear":
            clear_operator_credentials(settings)
            print("credenciais do operador removidas")
            return 0
        if args.auth_command == "set-password":
            password = _prompt_operator_password()
            if password is None:
                return 2
            credentials = store_operator_credentials(settings, password, args.username)
            print(f"credenciais do operador salvas no keyring (usuário: {credentials.username})")
            print(
                "configure AUTH_ENABLED=true e AUTH_CREDENTIAL_SOURCE=keyring no .env "
                "para ativar o login."
            )
            return 0
        if args.auth_command == "generate-env":
            password = _prompt_operator_password()
            if password is None:
                return 2
            credentials = generate_operator_credentials(settings, password, args.username)
            print(f"AUTH_USERNAME='{credentials.username}'")
            print(f"AUTH_PASSWORD_HASH='{credentials.password_hash}'")
            print(f"AUTH_SESSION_SECRET='{credentials.session_secret}'")
            print("cole as linhas no .env (chmod 600) e defina AUTH_ENABLED=true.")
            return 0
    except CredentialsError as exc:
        print(f"auth: {exc}")
        return 1
    return 2


_ONBOARDING_MARKS = {CHECK_OK: "ok", CHECK_WARN: "aviso", CHECK_FAIL: "falha"}


def _print_onboarding_report(report: OnboardingReport) -> None:
    print(f"{report.slug} — {report.name} (status: {report.status})")
    for check in report.checks:
        detail = f": {check.detail}" if check.detail else ""
        print(f"  [{_ONBOARDING_MARKS[check.status]:5}] {check.label}{detail}")
        if check.hint:
            print(f"           {check.hint}")
    if report.auto_ready:
        print("Pronto para coleta automática.")
    elif report.ready:
        print("Sem bloqueios; mude status para 'ready' para entrar na coleta automática.")
    else:
        print(f"{len(report.blockers)} bloqueio(s) para ativar.")


def _plugin_target_dir(settings: Settings, slug: str, explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve() / slug
    roots = settings.plugin_path_list
    if roots:
        return roots[0].expanduser().resolve() / slug
    return Path(corretor.__file__).resolve().parent / "plugins" / slug


def _load_error_for(path: Path) -> str:
    registry = PluginRegistry([path.parent])
    for error in registry.errors:
        if Path(error.path).resolve() == path:
            return error.error
    return ""


def _plugin_new(
    settings: Settings,
    slug: str,
    name: str,
    requires_session: bool,
    explicit_dir: str | None,
) -> int:
    target = _plugin_target_dir(settings, slug, explicit_dir)
    try:
        created = scaffold_plugin(target, slug, name, requires_session=requires_session)
    except (ValueError, FileExistsError, FileNotFoundError) as exc:
        print(f"plugin: {exc}")
        return 1
    print(f"plugin criado em {target}")
    for file in created:
        print(f"  {file.name}")

    builtin_root = Path(corretor.__file__).resolve().parent / "plugins"
    roots = [builtin_root, *(path.expanduser().resolve() for path in settings.plugin_path_list)]
    if target.parent not in roots:
        print(
            f"aviso: adicione {target.parent} em PLUGIN_PATHS para o painel carregar este plugin."
        )

    report = onboarding_report_for(target, scripts_dirs=default_script_dirs())
    print("")
    _print_onboarding_report(report)
    print(
        "Próximos passos: implemente fetch_pending(), ajuste "
        f"{target / 'manifest.yaml'} e rode `plugin check {slug}`."
    )
    return 0


def _plugin_check(container: Container, slug: str, path: str | None) -> int:
    if path:
        target = Path(path).expanduser().resolve()
        if not target.is_dir():
            print(f"plugin: diretório não encontrado: {target}")
            return 2
        report = onboarding_report_for(
            target,
            scripts_dirs=default_script_dirs(),
            load_error=_load_error_for(target),
        )
        _print_onboarding_report(report)
        return 0 if report.ready else 1

    manifests = container.plugins.manifests()
    if slug != "all":
        manifests = [manifest for manifest in manifests if manifest.slug == slug]
        if not manifests:
            print(f"plugin não encontrado: {slug}")
            return 2
    errors_by_path = {Path(error.path).resolve(): error.error for error in container.plugins.errors}
    exit_code = 0
    for index, manifest in enumerate(manifests):
        source = container.plugins.source_for(manifest.slug)
        if source is None:
            continue
        target = Path(source).resolve()
        report = onboarding_report_for(
            target,
            scripts_dirs=default_script_dirs(),
            load_error=errors_by_path.get(target, ""),
        )
        if index:
            print("")
        _print_onboarding_report(report)
        if not report.ready:
            exit_code = 1
    return exit_code


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    _configure_logging(args.log_level or settings.log_level, settings.log_format)
    container = Container(settings)

    if args.command == "init-db":
        container.init_db()
        print("banco inicializado")
        return 0

    if args.command == "seed":
        container.init_db()
        container.seed_demo()
        print("seed concluído")
        return 0

    if args.command == "credentials":
        return _credentials(settings, args.action, args.portal)

    if args.command == "auth":
        return _auth(settings, args)

    if args.command == "plugin":
        if args.plugin_command == "new":
            return _plugin_new(settings, args.slug, args.name, args.session, args.dir)
        return _plugin_check(container, args.slug, args.path)

    if args.command == "plugins":
        for manifest in container.plugins.manifests():
            print(f"{manifest.slug:16} {manifest.status:10} v{manifest.version:8} {manifest.name}")
        for error in container.plugins.errors:
            print(f"[ERRO] {error.path}: {error.error}")
        return 0

    if args.command == "collect":
        container.init_db()
        if args.slug == "all":
            ok = _print_outcomes(container.collect_all())
        else:
            ok = _print_outcomes([container.collect(args.slug)])
        return 0 if ok else 1

    if args.command == "mark-overdue":
        container.init_db()
        count = container.mark_overdue()
        print(f"{count} pendência(s) marcada(s) como vencida(s)")
        return 0

    if args.command == "purge-evidence":
        count = container.purge_evidence()
        print(f"{count} evidência(s) removida(s)")
        return 0

    if args.command == "purge-data":
        container.init_db()
        purged = container.purge_expired_data()
        print(
            f"{purged.get('events', 0)} evento(s), {purged.get('runs', 0)} execução(ões), "
            f"{purged.get('pendencies', 0)} pendência(s) antiga(s) removida(s)"
        )
        return 0

    if args.command == "backup":
        container.init_db()
        try:
            path = container.backup_database(Path(args.destination) if args.destination else None)
        except (ValueError, FileNotFoundError, OSError) as exc:
            print(f"backup: {exc}")
            return 1
        print(f"backup salvo em {path}")
        return 0

    if args.command == "scheduler":
        container.init_db()
        timezone = ZoneInfo(settings.timezone)
        scheduler = BlockingScheduler(timezone=timezone)
        scheduler.add_job(
            container.run_daily_job,
            daily_collection_trigger(settings),
            id="daily_collection",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        print(
            f"scheduler ativo: {settings.scheduler_hour:02d}:"
            f"{settings.scheduler_minute:02d} ({settings.timezone})"
        )
        try:
            scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown(wait=False)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
