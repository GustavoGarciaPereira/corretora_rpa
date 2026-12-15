from __future__ import annotations

import logging
import os
import stat
from collections.abc import Iterable
from pathlib import Path

logger = logging.getLogger(__name__)

PRIVATE_DIR_MODE = 0o700
PRIVATE_FILE_MODE = 0o600


def apply_private_umask() -> None:
    """Faz novos arquivos/diretórios nascerem legíveis apenas pelo dono."""
    os.umask(0o077)


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    try:
        path.chmod(PRIVATE_DIR_MODE)
    except OSError:
        logger.warning("não foi possível restringir permissões do diretório %s", path)


def secure_file(path: Path) -> None:
    try:
        path.chmod(PRIVATE_FILE_MODE)
    except FileNotFoundError:
        return
    except OSError:
        logger.warning("não foi possível restringir permissões do arquivo %s", path)


def write_private_text(path: Path, content: str) -> None:
    ensure_private_dir(path.parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(path, flags, PRIVATE_FILE_MODE)
    try:
        os.fchmod(fd, PRIVATE_FILE_MODE)
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except Exception:
        os.close(fd)
        raise
    with handle:
        handle.write(content)


def write_private_atomic(path: Path, content: str) -> None:
    ensure_private_dir(path.parent)
    temporary = path.with_suffix(path.suffix + ".tmp")
    write_private_text(temporary, content)
    os.replace(temporary, path)
    secure_file(path)


def warn_if_sensitive_paths_exposed(paths: Iterable[Path]) -> list[Path]:
    """Registra aviso quando um arquivo/diretório sensível está aberto ao grupo/outros."""
    exposed: list[Path] = []
    for path in paths:
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError:
            continue
        if mode & 0o077:
            exposed.append(path)
            logger.warning(
                "permissões abertas em %s (%03o); restrinja com chmod 600/700",
                path,
                mode,
            )
    return exposed


__all__ = [
    "PRIVATE_DIR_MODE",
    "PRIVATE_FILE_MODE",
    "apply_private_umask",
    "ensure_private_dir",
    "secure_file",
    "warn_if_sensitive_paths_exposed",
    "write_private_atomic",
    "write_private_text",
]
