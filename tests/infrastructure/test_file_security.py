from __future__ import annotations

import stat

from corretor.infrastructure.file_security import (
    PRIVATE_DIR_MODE,
    PRIVATE_FILE_MODE,
    warn_if_sensitive_paths_exposed,
    write_private_atomic,
    write_private_text,
)


def test_write_private_text_cria_diretorio_e_arquivo_privados(tmp_path) -> None:
    directory = tmp_path / "dados" / "privado"
    path = directory / "segredo.json"

    write_private_text(path, "{}")

    assert stat.S_IMODE(directory.stat().st_mode) == PRIVATE_DIR_MODE
    assert stat.S_IMODE(path.stat().st_mode) == PRIVATE_FILE_MODE
    assert path.read_text(encoding="utf-8") == "{}"


def test_write_private_atomic_troca_conteudo_com_modo_privado(tmp_path) -> None:
    path = tmp_path / "resultado.json"

    write_private_atomic(path, '{"status": "running"}')
    write_private_atomic(path, '{"status": "success"}')

    assert path.read_text(encoding="utf-8") == '{"status": "success"}'
    assert stat.S_IMODE(path.stat().st_mode) == PRIVATE_FILE_MODE
    assert not path.with_suffix(".json.tmp").exists()


def test_warn_if_sensitive_paths_exposed_detecta_permissoes_abertas(tmp_path, caplog) -> None:
    aberto = tmp_path / "aberto.txt"
    aberto.write_text("x", encoding="utf-8")
    aberto.chmod(0o644)
    fechado = tmp_path / "fechado.txt"
    fechado.write_text("x", encoding="utf-8")
    fechado.chmod(0o600)

    exposed = warn_if_sensitive_paths_exposed([aberto, fechado, tmp_path / "ausente"])

    assert exposed == [aberto]
    assert "permissões abertas" in caplog.text
