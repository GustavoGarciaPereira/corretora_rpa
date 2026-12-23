from __future__ import annotations

import asyncio
import importlib.util
import stat
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_tool(name: str):
    path = ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_tool_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BRADESCO = _load_tool("auto_login_bradesco")
ALLIANZ = _load_tool("auto_login_allianz")


class FakePage:
    def __init__(self) -> None:
        self.calls = 0

    async def screenshot(self, path: str, full_page: bool = True) -> None:
        self.calls += 1
        Path(path).write_bytes(b"imagem")


def test_write_result_redige_url_e_grava_privado(tmp_path) -> None:
    for module in (BRADESCO, ALLIANZ):
        result_path = tmp_path / f"{module.__name__}.json"
        started = datetime.now(UTC)

        module.write_result(
            result_path,
            "error",
            "falha https://portal.example/x?token=SEGREDO",
            started,
        )

        content = result_path.read_text(encoding="utf-8")
        assert "SEGREDO" not in content
        assert "redacted" in content.lower()
        assert stat.S_IMODE(result_path.stat().st_mode) == 0o600


def test_screenshot_nao_captura_depois_de_credenciais(tmp_path) -> None:
    for module in (BRADESCO, ALLIANZ):
        page = FakePage()
        result_path = tmp_path / f"{module.__name__}.json"

        blocked = asyncio.run(
            module._capture_screenshot(page, result_path, credentials_entered=True)
        )
        assert blocked == ""
        assert page.calls == 0
        assert not result_path.with_suffix(".png").exists()

        allowed = asyncio.run(
            module._capture_screenshot(page, result_path, credentials_entered=False)
        )
        assert allowed
        assert page.calls == 1
        png = result_path.with_suffix(".png")
        assert stat.S_IMODE(png.stat().st_mode) == 0o600


def test_parsers_dos_workers_compartilham_contrato() -> None:
    for name, timeout in (
        ("auto_login_bradesco", 120),
        ("auto_login_allianz", 120),
        ("renew_bradesco", 600),
        ("renew_allianz", 600),
    ):
        module = _load_tool(name)
        args = module.build_parser().parse_args(
            ["--state", "s.json", "--result", "r.json", "--url", "https://exemplo"]
        )
        assert args.timeout == timeout


def test_prepare_worker_limpa_screenshot_antigo_e_cria_diretorios(tmp_path) -> None:
    from corretor.infrastructure.portal_worker import prepare_worker

    result_path = tmp_path / "a" / "result.json"
    state_path = tmp_path / "b" / "state.json"
    result_path.parent.mkdir()
    result_path.with_suffix(".png").write_bytes(b"antigo")

    prepare_worker(result_path, state_path)

    assert not result_path.with_suffix(".png").exists()
    assert state_path.parent.is_dir()
    assert stat.S_IMODE(state_path.parent.stat().st_mode) == 0o700
