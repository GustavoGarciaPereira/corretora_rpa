from __future__ import annotations

import pytest

from corretor.infrastructure import tool_paths


def test_tool_script_path_no_checkout() -> None:
    path = tool_paths.tool_script_path("renew_bradesco.py")

    assert path.is_file()
    assert path.name == "renew_bradesco.py"


def test_tool_script_path_usa_copia_embutida_no_wheel(tmp_path, monkeypatch) -> None:
    empty_base = tmp_path / "sem-checkout"
    package = tmp_path / "site-packages" / "corretor"
    embedded = package / "embedded_tools"
    embedded.mkdir(parents=True)
    bundled = embedded / "renew_allianz.py"
    bundled.write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setattr(tool_paths, "BASE_DIR", empty_base)
    monkeypatch.setattr(tool_paths, "PACKAGE_ROOT", package)

    resolved = tool_paths.tool_script_path("renew_allianz.py")

    assert resolved == bundled


def test_tool_script_path_ausente_gera_erro_claro(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(tool_paths, "BASE_DIR", tmp_path / "a")
    monkeypatch.setattr(tool_paths, "PACKAGE_ROOT", tmp_path / "b")

    with pytest.raises(FileNotFoundError, match="script auxiliar não encontrado"):
        tool_paths.tool_script_path("nao_existe.py")
