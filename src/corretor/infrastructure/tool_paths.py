from __future__ import annotations

from pathlib import Path

from .config import BASE_DIR

PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def tool_script_path(script: str) -> Path:
    """Localiza um script auxiliar no checkout ou no pacote instalado."""
    for candidate in (
        BASE_DIR / "tools" / script,
        PACKAGE_ROOT / "embedded_tools" / script,
    ):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"script auxiliar não encontrado: {script}")
