from __future__ import annotations

import contextlib
import time
from typing import Any
from urllib.parse import urlparse


def is_allianz_login_url(url: str) -> bool:
    parsed = urlparse(url)
    path = parsed.path.lower()
    return "/idp/" in path or "/login" in path or "/public/home" in path


def is_allianz_private_url(url: str) -> bool:
    return "/private/" in urlparse(url).path.lower()


async def is_allianz_checksum_error(page: Any) -> bool:
    """Reconhece a página de erro de checksum do webdesk legado.

    O app ``drbl13`` só aceita a primeira entrada pelo ``SEAServlet`` da SPA,
    que carrega checksum/timestamp/token. Um deep link direto cai em
    ``drwd00/SEATemplates/errServlet.jsp?err=error.checksum.validation``.
    """
    try:
        url = page.url.lower()
    except Exception:  # noqa: BLE001 - página pode estar fechando
        url = ""
    if "errservlet.jsp" in url and "checksum" in url:
        return True

    try:
        title = (await page.title()).lower()
    except Exception:  # noqa: BLE001
        title = ""
    if "gestão de erros" not in title and "gestao de erros" not in title:
        return False

    try:
        text = (await page.locator("body").inner_text(timeout=2_000)).lower()
    except Exception:  # noqa: BLE001
        return False
    return (
        "erro de validação de dados" in text
        or "erro de validacao de dados" in text
        or "checksum" in text
    )


async def _visible(page: Any, selector: str) -> bool:
    locator = page.locator(selector)
    return bool(await locator.count()) and await locator.first.is_visible()


async def has_login_form(page: Any) -> bool:
    return await _visible(page, "input[name='username']") and await _visible(
        page, "input[name='password']"
    )


def _targets(page: Any) -> list[Any]:
    targets = [page]
    context = getattr(page, "context", None)
    if context is not None:
        with contextlib.suppress(Exception):
            targets.extend(context.pages)
    for target in list(targets):
        with contextlib.suppress(Exception):
            targets.extend(target.frames)
    return targets


async def has_legacy_table(page: Any) -> bool:
    for target in _targets(page):
        try:
            table = target.locator("table#tableResult")
            if await table.count() and await table.first.is_visible():
                return True
        except Exception:  # noqa: BLE001 - frame pode estar fechando
            continue
    return False


async def wait_for_legacy_table(page: Any, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if await has_legacy_table(page):
            return True
        await page.wait_for_timeout(500)
    return False


async def wait_for_private_area(page: Any, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if is_allianz_private_url(page.url):
                return True
        except Exception:  # noqa: BLE001 - página pode estar fechando
            return False
        await page.wait_for_timeout(500)
    return False


async def _submit_menu_form(page: Any) -> bool:
    for target in _targets(page):
        try:
            submitted = await target.evaluate(
                """() => {
                  const form = document.getElementById('formMenu');
                  const sel = form && form.querySelector('input[name="menuSel"]');
                  if (!form || !sel) return false;
                  sel.value = 'irInadimplentes';
                  form.submit();
                  return true;
                }"""
            )
            if submitted:
                return True
        except Exception:  # noqa: BLE001 - frame pode estar fechando
            continue
    return False


async def _open_inadimplentes(page: Any, timeout_s: float) -> bool:
    """Abre a tela 'Parcelas Inadimplentes' dentro do app legado."""
    deadline = time.monotonic() + timeout_s
    last_action = 0.0
    clicked = False
    submitted = False
    while time.monotonic() < deadline:
        if await has_legacy_table(page):
            return True
        if time.monotonic() - last_action >= 5:
            if not clicked:
                for target in _targets(page):
                    try:
                        link = target.locator("#irInadimplentes")
                        if await link.count():
                            # O item pode estar em um menu recolhido; o clique
                            # via DOM dispara o mesmo sendMenuEvent do portal.
                            await link.first.evaluate("e => e.click()")
                            clicked = True
                            last_action = time.monotonic()
                            break
                    except Exception:  # noqa: BLE001 - frame pode estar fechando
                        continue
            if (
                not submitted
                and time.monotonic() - last_action >= 5
                and await _submit_menu_form(page)
            ):
                submitted = True
                last_action = time.monotonic()
        await page.wait_for_timeout(500)
    return await has_legacy_table(page)


# Replica o formulário que a SPA monta em /private/application/static. O
# checksum é obtido do próprio BFF com o token da sessão; nada é forjado.
_CHECKSUM_TARGET = (
    "/drbl13/SEAServlet?styleLine=styleLine13&epac2=S&principal=true&tela=I"
    "&action=start&codCia=4&cia=4"
)

_CHECKSUM_LAUNCH_JS = """
async (target) => {
  let token = sessionStorage.getItem('access_token');
  for (let i = 0; i < 20 && !token; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 250));
    token = sessionStorage.getItem('access_token');
  }
  if (!token) return {ok: false, reason: 'access_token ausente'};
  let agente7 = sessionStorage.getItem('epac-agente7');
  for (let i = 0; i < 20 && !agente7; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 250));
    agente7 = sessionStorage.getItem('epac-agente7');
  }
  if (!agente7) {
    const lines = (document.body.innerText || '').split('\\n');
    const index = lines.findIndex((item) => item.includes('Corretor principal'));
    const chunk = index >= 0 ? lines.slice(index, index + 3).join(' ') : '';
    const match = chunk.match(/(\\d{3,})/);
    if (match) agente7 = match[1];
  }
  if (agente7 && !/[?&]agente7=/.test(target)) {
    target += '&agente7=' + encodeURIComponent(agente7);
  }
  const headers = {Authorization: 'bearer ' + token};
  headers['X-Rws-RootApp'] = 'ngx-azb-epac';
  headers['epac-company-id'] = sessionStorage.getItem('companyId') || 'BRA';
  const response = await fetch(
    '/rws-bff-azb-epac/api/private/checksum?url=' + encodeURIComponent(target),
    {headers, credentials: 'same-origin'}
  );
  if (!response.ok) return {ok: false, reason: 'checksum HTTP ' + response.status};
  const payload = await response.json();
  const data = payload && payload.data;
  if (!data || !data.urlOutput || !data.parameters) {
    return {ok: false, reason: 'resposta de checksum invalida'};
  }
  const origin = location.origin;
  const action = data.urlOutput.startsWith('/')
    ? origin + data.urlOutput
    : data.urlOutput;
  let frame = document.getElementById('appArea');
  if (!frame) {
    frame = document.createElement('iframe');
    frame.id = 'appArea';
    frame.name = 'appArea';
    frame.style.width = '100%';
    frame.style.height = '1000px';
    frame.style.border = '0';
    document.body.appendChild(frame);
  }
  const form = document.createElement('form');
  form.method = data.formMethod || 'post';
  form.action = action;
  form.target = 'appArea';
  form.style.display = 'none';
  form.innerHTML = data.parameters;
  const tokenInput = document.createElement('input');
  tokenInput.type = 'hidden';
  tokenInput.name = 'token';
  tokenInput.value = data.token || '';
  form.appendChild(tokenInput);
  document.body.appendChild(form);
  form.submit();
  return {ok: true};
}
"""


async def _checksum_fallback(page: Any, timeout_s: float) -> bool:
    try:
        result = await page.evaluate(_CHECKSUM_LAUNCH_JS, _CHECKSUM_TARGET)
    except Exception:  # noqa: BLE001 - página pode estar fechando
        return False
    if not isinstance(result, dict) or not result.get("ok"):
        return False
    return await _open_inadimplentes(page, timeout_s)


async def open_allianz_legacy_app(page: Any, timeout_s: float = 30) -> bool:
    """Abre o legado pelo handshake de checksum da própria SPA.

    Replica o formulário que a SPA envia ao ``SEAServlet`` e abre
    ``Parcelas Inadimplentes`` no iframe. Nunca navega direto para
    ``/drbl13``; o deep link sem o checksum é rejeitado pelo portal.
    """
    if await has_legacy_table(page):
        return True
    return await _checksum_fallback(page, timeout_s)


__all__ = [
    "has_legacy_table",
    "has_login_form",
    "is_allianz_checksum_error",
    "is_allianz_login_url",
    "is_allianz_private_url",
    "open_allianz_legacy_app",
    "wait_for_legacy_table",
    "wait_for_private_area",
]
