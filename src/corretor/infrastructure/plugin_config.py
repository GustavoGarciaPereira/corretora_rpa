from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import SecretStr

from corretor.domain.entities import AdapterManifest, PluginContext

from .config import BASE_DIR, Settings

_MISSING = object()
BUILTIN_PLUGINS_ROOT = Path(__file__).resolve().parents[1] / "plugins"


def load_manifest_file(path: Path) -> AdapterManifest:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("manifest.yaml deve ser um mapa")
    return AdapterManifest(**data)


def iter_plugin_manifests(settings: Settings) -> list[AdapterManifest]:
    roots = [BUILTIN_PLUGINS_ROOT, *settings.plugin_path_list]
    manifests: list[AdapterManifest] = []
    for root in roots:
        if not root.exists():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name.startswith("_"):
                continue
            manifest_path = child / "manifest.yaml"
            if not manifest_path.is_file():
                continue
            try:
                manifests.append(load_manifest_file(manifest_path))
            except Exception:  # noqa: BLE001 - loader real reporta erros; aqui só config
                continue
    return manifests


def manifest_for_slug(settings: Settings, slug: str) -> AdapterManifest | None:
    for manifest in iter_plugin_manifests(settings):
        if manifest.slug == slug:
            return manifest
    return None


def _coerce_value(manifest: AdapterManifest, key: str, value: object, default: object) -> object:
    if key in manifest.secret_config:
        if value is None or value == "":
            return None
        if isinstance(value, SecretStr):
            return value
        return SecretStr(str(value))
    if key.endswith("_state_path"):
        if value is None or str(value).strip() == "":
            return ""
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = BASE_DIR / path
        return str(path)
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(default, int) and not isinstance(default, bool):
        try:
            return int(str(value).strip())
        except ValueError:
            return default
    if isinstance(default, float):
        try:
            return float(str(value).strip())
        except ValueError:
            return default
    if isinstance(default, str):
        return str(value)
    return value


def resolve_plugin_value(
    settings: Settings,
    manifest: AdapterManifest,
    key: str,
    default: object = _MISSING,
) -> object:
    fallback = manifest.config.get(key, None if default is _MISSING else default)
    extra = settings.__pydantic_extra__ or {}
    if key.upper() in os.environ:
        raw = os.environ[key.upper()]
    elif key in extra:
        raw = extra[key]
    elif key in manifest.config:
        raw = manifest.config[key]
    elif default is not _MISSING:
        raw = default
    else:
        return None
    return _coerce_value(manifest, key, raw, fallback)


def build_plugin_context(
    settings: Settings,
    manifests: Sequence[AdapterManifest] | None = None,
) -> PluginContext:
    selected = manifests if manifests is not None else iter_plugin_manifests(settings)
    values: dict[str, Any] = {}
    for manifest in selected:
        config = manifest.config or {}
        keys = list(config)
        keys.extend(key for key in manifest.secret_config if key not in config)
        for key in keys:
            default = config.get(key)
            values[key] = resolve_plugin_value(settings, manifest, key, default)
    return PluginContext(settings=values)


__all__ = [
    "build_plugin_context",
    "iter_plugin_manifests",
    "load_manifest_file",
    "manifest_for_slug",
    "resolve_plugin_value",
]
