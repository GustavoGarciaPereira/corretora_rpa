from __future__ import annotations

import argparse
import getpass
from pathlib import Path
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler

from corretor.infrastructure.config import Settings
from corretor.infrastructure.container import Container
from corretor.infrastructure.credentials import (
    CredentialsError,
    clear_credentials_for_profile,
    resolve_credentials_for_profile,
    store_credentials_for_profile,
)
from corretor.infrastructure.logging import configure_logging
from corretor.infrastructure.plugin_config import manifest_for_slug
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
