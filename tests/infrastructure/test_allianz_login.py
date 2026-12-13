from __future__ import annotations

import asyncio

from corretor.infrastructure.allianz_login import (
    is_allianz_checksum_error,
    is_allianz_private_url,
    open_allianz_legacy_app,
    wait_for_private_area,
)


class FakeLocator:
    def __init__(self, count: int = 0, text: str = "") -> None:
        self._count = count
        self._text = text

    async def count(self) -> int:
        return self._count

    @property
    def first(self) -> FakeLocator:
        return self

    async def is_visible(self) -> bool:
        return self._count > 0

    async def inner_text(self, timeout: int | None = None) -> str:
        return self._text


class FakePage:
    def __init__(
        self,
        *,
        url: str = "",
        title: str = "",
        body: str = "",
        table: int = 0,
        evaluate_result: dict | None = None,
    ) -> None:
        self.url = url
        self._title = title
        self.body = FakeLocator(text=body)
        self.table = FakeLocator(count=table)
        self.frames: list[FakePage] = []
        self.evaluate_result = evaluate_result or {"ok": False}

    async def title(self) -> str:
        return self._title

    def locator(self, selector: str) -> FakeLocator:
        if selector == "table#tableResult":
            return self.table
        return self.body

    async def wait_for_timeout(self, timeout_ms: int) -> None:
        return None

    async def evaluate(self, script: str, arg: object | None = None) -> dict:
        if self.evaluate_result.get("ok"):
            self.table._count = 1
        return self.evaluate_result


def test_detecta_erro_de_checksum_pela_url() -> None:
    page = FakePage(
        url=(
            "https://www.allianznet.com.br/drwd00/SEATemplates/"
            "errServlet.jsp?err=error.checksum.validation"
        ),
        title="Gestão de erros",
        body="Erro de validação de dados",
    )

    assert asyncio.run(is_allianz_checksum_error(page)) is True


def test_detecta_erro_de_checksum_pela_titulo_e_texto() -> None:
    page = FakePage(
        url="https://www.allianznet.com.br/drwd00/SEATemplates/errServlet.jsp",
        title="Gestão de erros",
        body="OCORREU O SEGUINTE ERRO: Erro de validação de dados",
    )

    assert asyncio.run(is_allianz_checksum_error(page)) is True


def test_pagina_normal_nao_e_erro_de_checksum() -> None:
    page = FakePage(
        url="https://www.allianznet.com.br/drbl13/avencer/control.do",
        title="Parcelas Inadimplentes",
        body="Recibo Parcela Apólice",
    )

    assert asyncio.run(is_allianz_checksum_error(page)) is False


def test_reconhece_area_privada_da_spa() -> None:
    assert is_allianz_private_url("https://www.allianznet.com.br/ngx-azb-epac/private/home")
    assert not is_allianz_private_url("https://www.allianznet.com.br/ngx-azb-epac/public/home")


def test_aguarda_area_privada() -> None:
    page = FakePage(url="https://www.allianznet.com.br/ngx-azb-epac/private/home")

    assert asyncio.run(wait_for_private_area(page, timeout_s=0.1)) is True


def test_open_legacy_app_sem_checksum_retorna_false() -> None:
    page = FakePage(table=0)

    assert asyncio.run(open_allianz_legacy_app(page, timeout_s=0.1)) is False


def test_open_legacy_app_usa_checksum() -> None:
    page = FakePage(table=0, evaluate_result={"ok": True})

    assert asyncio.run(open_allianz_legacy_app(page, timeout_s=0.1)) is True
