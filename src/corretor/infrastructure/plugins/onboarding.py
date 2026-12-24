from __future__ import annotations

import ast
import re
from collections.abc import Sequence
from pathlib import Path

import yaml

from corretor.application.logic import (
    OnboardingReport,
    PluginFacts,
    build_onboarding_report,
)
from corretor.domain.entities import AdapterManifest

from .recipe import load_recipe_file

FORBIDDEN_IMPORT_PREFIXES: tuple[str, ...] = (
    "corretor.infrastructure",
    "corretor.interfaces",
)


def _package_root() -> Path:
    import corretor

    return Path(corretor.__file__).resolve().parent


def template_dir() -> Path:
    return _package_root() / "plugins" / "_template"


def default_script_dirs() -> list[Path]:
    """Locais onde os scripts de sessão podem morar (wheel ou checkout)."""

    dirs = [_package_root() / "embedded_tools"]
    repository_tools = _package_root().parents[1] / "tools"
    dirs.append(repository_tools)
    return [path for path in dirs if path.is_dir()]


def _read_manifest(path: Path) -> tuple[AdapterManifest | None, str]:
    try:
        loaded = yaml.safe_load((path / "manifest.yaml").read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError("manifest.yaml deve ser um mapa")
        return AdapterManifest(**loaded), ""
    except Exception as exc:  # noqa: BLE001 - manifesto inválido vira diagnóstico
        return None, str(exc)


def _module_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def _defines_create_adapter(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "create_adapter"
        for node in tree.body
    )


def _defines_fetch_pending(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if (
                    isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and item.name == "fetch_pending"
                ):
                    return True
    return False


def _python_files(path: Path) -> list[Path]:
    return sorted(path.glob("*.py"))


def inspect_plugin_dir(
    path: Path,
    *,
    scripts_dirs: Sequence[Path] = (),
    load_error: str = "",
) -> PluginFacts:
    path = Path(path)
    manifest, manifest_error = _read_manifest(path)

    plugin_module = (path / "plugin.py").exists()
    recipe_path = path / "recipe.yaml"
    recipe_file = recipe_path.is_file()
    recipe_error = ""
    if recipe_file:
        try:
            load_recipe_file(recipe_path)
        except Exception as exc:  # noqa: BLE001 - receita inválida vira diagnóstico
            recipe_error = str(exc)
    create_adapter = False
    fetch_pending = False
    imports: set[str] = set()
    for module_path in _python_files(path):
        try:
            imports.update(_module_imports(module_path))
            if module_path.name == "plugin.py":
                create_adapter = _defines_create_adapter(module_path)
            if _defines_fetch_pending(module_path):
                fetch_pending = True
        except (OSError, SyntaxError, ValueError):
            continue

    forbidden = tuple(
        sorted(
            name
            for name in imports
            if any(
                name == prefix or name.startswith(f"{prefix}.")
                for prefix in FORBIDDEN_IMPORT_PREFIXES
            )
        )
    )

    session = manifest.session if manifest is not None else None
    script_names = tuple(
        name
        for name in (
            session.renewal_script if session else "",
            session.auto_login_script if session else "",
        )
        if name.strip()
    )
    search_dirs = [Path(item) for item in scripts_dirs]
    missing_scripts = tuple(
        name
        for name in script_names
        if not any((directory / name).is_file() for directory in search_dirs)
    )

    config = manifest.config if manifest is not None else {}
    secret_config = manifest.secret_config if manifest is not None else ()
    secrets_with_default = tuple(key for key in secret_config if config.get(key) not in (None, ""))

    return PluginFacts(
        slug=manifest.slug if manifest is not None else str(path.name),
        name=manifest.name if manifest is not None else str(path.name),
        status=manifest.status if manifest is not None else "discovery",
        mode=manifest.mode if manifest is not None else "python",
        requires_session=bool(manifest.requires_session) if manifest is not None else False,
        read_only=bool(manifest is not None and "read_only" in manifest.capabilities),
        manifest_error=manifest_error,
        load_error=load_error,
        plugin_module=plugin_module,
        create_adapter=create_adapter,
        fetch_pending=fetch_pending,
        recipe_file=recipe_file,
        recipe_error=recipe_error,
        forbidden_imports=forbidden,
        session_state_path=session.state_path if session else "",
        session_login_url=session.login_url if session else "",
        session_renewal_script=session.renewal_script if session else "",
        session_auto_login_script=session.auto_login_script if session else "",
        session_worker_markers=session.worker_markers if session else (),
        session_credential_source=session.credential_source if session else "keyring",
        session_credential_env_keys=session.credential_env_keys if session else (),
        session_auto_login_enabled=bool(session.auto_login_enabled) if session else False,
        missing_scripts=missing_scripts,
        config_keys=tuple(sorted(config)),
        secret_config=tuple(secret_config),
        secrets_with_default=secrets_with_default,
    )


def _pascal_case(slug: str) -> str:
    return "".join(part.capitalize() for part in re.split(r"[-_]", slug) if part)


def _manifest_payload(slug: str, name: str, requires_session: bool) -> dict:
    env_prefix = slug.upper().replace("-", "_")
    payload: dict = {
        "slug": slug,
        "name": name,
        "version": "0.1.0",
        "description": f"Coleta de parcelas pendentes em {name}",
        "mode": "python",
        "status": "discovery",
        "capabilities": ["read_only"],
        "requires_session": requires_session,
    }
    if requires_session:
        payload["session"] = {
            "state_path": f"data/sessions/{slug}.json",
            "login_url": "",
            "renewal_script": "",
            "auto_login_script": "",
            "manual_hint": "Abra o portal e conclua o login para salvar a sessão.",
            "credential_source": "keyring",
            "credential_env_keys": [f"{env_prefix}_LOGIN", f"{env_prefix}_PASSWORD"],
        }
    return payload


def scaffold_plugin(
    target_dir: Path,
    slug: str,
    name: str,
    *,
    requires_session: bool = False,
) -> list[Path]:
    """Cria um plugin a partir do modelo `_template`, sem sobrescrever nada."""

    target_dir = Path(target_dir)
    AdapterManifest(slug=slug, name=name, version="0.1.0")
    if target_dir.exists():
        raise FileExistsError(f"já existe: {target_dir}")

    template = template_dir()
    if not template.is_dir():
        raise FileNotFoundError(f"modelo de plugin não encontrado em {template}")

    class_name = f"{_pascal_case(slug)}Adapter"
    target_dir.mkdir(parents=True)
    created: list[Path] = []

    manifest_path = target_dir / "manifest.yaml"
    manifest_path.write_text(
        yaml.safe_dump(
            _manifest_payload(slug, name, requires_session),
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    created.append(manifest_path)

    for module_name in ("plugin.py", "adapter.py"):
        content = (template / module_name).read_text(encoding="utf-8")
        content = content.replace("TemplateAdapter", class_name)
        content = content.replace(
            "plugin de exemplo ainda não implementado",
            f"coleta de {name} ainda não implementada",
        )
        destination = target_dir / module_name
        destination.write_text(content, encoding="utf-8")
        created.append(destination)

    readme_path = target_dir / "README.md"
    readme_path.write_text(
        "\n".join(
            [
                f"# {name}",
                "",
                f"Plugin de coleta de parcelas pendentes de {name}.",
                "",
                "## Próximos passos",
                "",
                "1. Implemente `adapter.fetch_pending()` com o snapshot completo.",
                "2. Ajuste a sessão em `manifest.yaml` (se o portal exigir login).",
                "3. Rode `python -m corretor.cli plugin check " + slug + "`.",
                "4. Valide coletas reais `SUCCESS` e mude `status` para `ready`.",
                "",
                "Regras: falha ou parse parcial levanta `AdapterError`; nada de",
                "credenciais no código; o plugin importa apenas `corretor.domain`.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    created.append(readme_path)
    return created


def onboarding_report_for(
    path: Path,
    *,
    scripts_dirs: Sequence[Path] = (),
    load_error: str = "",
) -> OnboardingReport:
    return build_onboarding_report(
        inspect_plugin_dir(path, scripts_dirs=scripts_dirs, load_error=load_error)
    )
