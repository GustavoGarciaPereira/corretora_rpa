from __future__ import annotations

import pytest
from pydantic import SecretStr

from corretor.domain.entities import AdapterManifest, PluginContext
from corretor.domain.errors import AdapterNotConfigured, AdapterSessionExpired
from corretor.plugins.bradesco.adapter import BradescoAdapter, PlaywrightError
from corretor.plugins.bradesco.api_adapter import BradescoApiAdapter
from corretor.plugins.bradesco.plugin import create_adapter


def manifest() -> AdapterManifest:
    return AdapterManifest(
        slug="bradesco",
        name="Bradesco Seguros",
        version="0.1.0",
        status="discovery",
        requires_session=True,
    )


def test_por_padrao_coleta_somente_parcelas() -> None:
    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    assert adapter.collect_parcelas is True
    assert adapter.collect_proposals is False


def test_sem_parcelas_e_sem_propostas_falha_explicitamente() -> None:
    adapter = BradescoAdapter(
        manifest(),
        PluginContext(
            settings={
                "bradesco_collect_parcelas": False,
                "bradesco_collect_proposals": False,
            }
        ),
    )
    with pytest.raises(AdapterNotConfigured, match="desativada"):
        adapter.fetch_pending()


def test_sem_sessao_salva_falha_como_expirada(tmp_path) -> None:
    adapter = BradescoAdapter(
        manifest(),
        PluginContext(
            settings={
                "bradesco_consulta_expressa_url": "https://example.invalid/consulta",
                "bradesco_state_path": str(tmp_path / "ausente.json"),
            }
        ),
    )
    with pytest.raises(AdapterSessionExpired, match="não encontrada"):
        adapter.fetch_pending()


def test_modo_api_usa_adapter_oficial() -> None:
    adapter = create_adapter(
        manifest(),
        PluginContext(
            settings={
                "bradesco_mode": "api",
                "bradesco_api_client_id": "client",
                "bradesco_api_client_secret": SecretStr("secret"),
                "bradesco_api_cnpj_provedor": "12345678000195",
                "bradesco_api_cpf_cnpj_corretor": "12345678901",
            }
        ),
    )
    assert isinstance(adapter, BradescoApiAdapter)


def test_modo_html_forca_fallback() -> None:
    adapter = create_adapter(
        manifest(),
        PluginContext(settings={"bradesco_mode": "html"}),
    )
    assert isinstance(adapter, BradescoAdapter)


class FakePage:
    def __init__(self, url: str, title: str = "", text: str = "") -> None:
        self.url = url
        self._title = title
        self._text = text

    def title(self) -> str:
        return self._title

    def inner_text(self, selector: str) -> str:
        return self._text


class FakeFrame:
    def __init__(self, url: str, content: str = "") -> None:
        self.url = url
        self._content = content

    def content(self) -> str:
        return self._content


def test_reconhece_login_por_url() -> None:
    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    page = FakePage("https://wwwn.bradescoseguros.com.br/nidp/idff/sso")
    assert adapter._is_login_page(page) is True


def test_reconhece_login_por_titulo() -> None:
    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    page = FakePage(
        "https://wwwn.bradescoseguros.com.br/pnegocios/arealogada/auto/",
        title="Access Gateway",
    )
    assert adapter._is_login_page(page) is True


def test_reconhece_login_por_texto() -> None:
    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    page = FakePage(
        "https://wwwn.bradescoseguros.com.br/pnegocios/arealogada/auto/",
        title="Portal de Negócios",
        text="Entre com seus dados para ter acesso às funcionalidades exclusivas.",
    )
    assert adapter._is_login_page(page) is True


def test_pagina_normal_nao_e_login() -> None:
    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    page = FakePage(
        "https://wwwn.bradescoseguros.com.br/pnegocios/arealogada/auto/servicos/consulta-expressa",
        title="Consulta expressa | Portal de Negócios",
        text="Painel Auto Serviços Consulta Expressa",
    )
    assert adapter._is_login_page(page) is False


def test_frame_de_login_por_url() -> None:
    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    frame = FakeFrame("https://wwwn.bradescoseguros.com.br/nidp/idff/sso")
    assert adapter._frame_is_login(frame) is True


def test_frame_normal_nao_e_login() -> None:
    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    frame = FakeFrame(
        "https://wwwn.bradescoseguros.com.br/INET-ConsultaExpressa/exibirFiltrosConsulta.do",
        content="<html><body>Consulta Expressa</body></html>",
    )
    assert adapter._frame_is_login(frame) is False


def test_sondagem_de_login_ignora_pagina_fechando() -> None:
    class ClosingPage(FakePage):
        def title(self) -> str:
            raise PlaywrightError("Target page, context or browser has been closed")

        def inner_text(self, selector: str) -> str:
            raise PlaywrightError("Target page, context or browser has been closed")

    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    page = ClosingPage(
        "https://wwwn.bradescoseguros.com.br/pnegocios/arealogada/auto/servicos/consulta-expressa"
    )
    assert adapter._is_login_page(page) is False


def test_sondagem_de_login_nao_engole_erro_inesperado() -> None:
    class BrokenPage(FakePage):
        def title(self) -> str:
            raise RuntimeError("bug inesperado")

    adapter = BradescoAdapter(manifest(), PluginContext(settings={}))
    page = BrokenPage(
        "https://wwwn.bradescoseguros.com.br/pnegocios/arealogada/auto/servicos/consulta-expressa"
    )
    with pytest.raises(RuntimeError, match="bug inesperado"):
        adapter._is_login_page(page)
