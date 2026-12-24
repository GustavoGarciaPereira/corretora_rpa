---
name: Corretor RPA — E2E e Playwright
description: Use ao validar o painel do Corretor RPA ou portais de seguradoras com Playwright: E2E com banco temporário, login manual assistido, HTMX, coleta pela UI e limpeza de artefatos sensíveis.
---

# Corretor RPA — E2E e Playwright

Procedimento para validar o painel e os portais reais sem contaminar o banco de
produção e sem vazar PII. Use junto com `AGENTS.md` (seções 0, 8, 11 e 12).

## Quando usar

- Mudou template, HTMX, filtros, detalhe, planilha, exportação ou `/plugins`.
- Precisa repetir a descoberta/login de uma seguradora com Playwright.
- Precisa provar o fluxo completo antes de um commit.

## Regras de segurança

- **Nunca** rode o E2E de escrita (status/histórico) no banco real. Copie o
  SQLite para `/tmp/opencode/e2e.db` e suba um painel separado.
- **Nunca** coloque credenciais, `state.json`, prints com PII ou CSVs reais no
  Git. Os artefatos de teste são locais e descartáveis.
- Use o **Chrome do sistema** (`channel="chrome"`). O Chromium bundled do
  Playwright pode não estar instalado.
- Login manual: não automatize captcha/MFA; o operador digita no Chrome.
- Antes de commitar: rode `pytest`/`ruff`, apresente o diff e espere o “ok”.

## 1. Painel E2E com banco temporário

```bash
# 1. Cópia consistente do SQLite real
uv run python - <<'PY'
import sqlite3
from pathlib import Path
src = Path("data/corretor.db")
dst = Path("/tmp/opencode/e2e.db")
dst.unlink(missing_ok=True)
with sqlite3.connect(src) as s, sqlite3.connect(dst) as d:
    s.backup(d)
PY

# 2. Painel temporário em outra porta (Xvfb; o navegador do Playwright é
#    aberto no DISPLAY real do operador)
PORT=6061 DATABASE_URL=sqlite:////tmp/opencode/e2e.db \
  EVIDENCE_DIR=/tmp/opencode/e2e-evidence \
  tools/run_panel_background.sh

# 3. Aguarde /health e rode o roteiro
PANEL_URL=http://127.0.0.1:6061 E2E_ALLOW_WRITES=1 \
  uv run python .opencode/skills/corretor-e2e/scripts/e2e_panel.py
```

O script cobre: dashboard, filtros encadeados, busca, detalhe, atualização de
status/histórico, HTMX da linha, planilha/exportação CSV, `/plugins`,
“Coletar agora”, `/runs` e `/health`.

### E2E sintético no CI (sem banco real)

O job `e2e` do workflow usa um banco em memória temporária, povoado por
`.opencode/skills/corretor-e2e/scripts/seed_e2e_fixture.py` (Allianz e Bradesco
com dados fictícios e datas futuras), e roda `e2e_panel.py` em modo headless:

```bash
export DATABASE_URL=sqlite:////tmp/opencode/ci-e2e/e2e.db
export EVIDENCE_DIR=/tmp/opencode/ci-e2e/evidence
export DISCOVERY_DIR=/tmp/opencode/ci-e2e/discovery
export BRADESCO_STATE_PATH=/tmp/opencode/ci-e2e/bradesco-state.json
export ALLIANZ_STATE_PATH=/tmp/opencode/ci-e2e/allianz-state.json
uv run python -m corretor.cli init-db
uv run python .opencode/skills/corretor-e2e/scripts/seed_e2e_fixture.py
uv run uvicorn corretor.main:app --host 127.0.0.1 --port 6061 &
curl -fsS http://127.0.0.1:6061/healthz
PANEL_URL=http://127.0.0.1:6061 E2E_ALLOW_WRITES=1 E2E_HEADLESS=1 \
  uv run python .opencode/skills/corretor-e2e/scripts/e2e_panel.py
```

O roteiro usa Chrome do sistema e cai no Chromium do Playwright se ele não
existir; a coleta pela UI aguarda o job em background terminar.

### Coleta pela UI

- O `POST /plugins/{slug}/collect` pode levar **>60s** quando a sessão expirou.
  No Playwright use `click(no_wait_after=True, timeout=10_000)` e depois
  `wait_for_url("**/plugins?**", timeout=180_000)`.
- `Aguardando intervenção` é um resultado válido quando a sessão expirou; o
  painel deve mostrar o aviso e `/runs` deve registrar a execução.
- Para testar o caminho de sucesso, gere uma sessão nova (seção 2) e repita.

## 2. Login manual e descoberta com Playwright

O `tools/discover_portal.py` espera ENTER. Para enviar o ENTER sem terminal
interativo, use um wrapper com `pty` e um arquivo-marcador:

1. Suba o Chrome visível no `DISPLAY=:0` e abra a URL do portal.
2. O operador faz o login e navega até a tela alvo.
3. O operador avisa “pronto”; o agente cria o marcador.
4. O wrapper envia `\n`; o script salva `state.json` e encerra.

Para a Allianz, entre em **Parcelas Inadimplentes** antes do ENTER: é isso que
grava o `JSESSIONID` do app legado `/drbl13`. Depois copie o estado para o
caminho configurado:

```bash
cp data/discovery/<slug>/<timestamp>/state.json data/sessions/<slug>.json
```

Nunca leia `senha` nem copie `links.txt`; a URL e o login são do operador.

## 3. Armadilhas de HTMX/Playwright

- **`#dashboard-content`**: o partial não inclui o wrapper. Use
  `hx-swap="innerHTML"`; `outerHTML` remove o alvo e o próximo filtro falha com
  `htmx:targetError`. Regressão em
  `tests/interfaces/test_dashboard_templates.py`.
- **Filtros encadeados**: após cada `select_option`, espere a URL/HTMX
  estabilizar (`wait_for_function`/`wait_for_url`) antes do próximo filtro.
- **Seletores ambíguos**: `get_by_text("Tratamento")` também casa com
  “Salvar tratamento”; use `exact=True`.
- **Navegação longa**: não envolva POSTs demorados em `expect_navigation` com
  timeout curto; use `no_wait_after` + espera explícita.
- **Sessão expirada**: o adapter pode levar ~60s para detectar e retornar
  `AGUARDANDO_INTERVENCAO`; não trate como falha de UI.

## 4. Limpeza

```bash
# Encerrar o painel temporário (não o real)
for pid in $(pgrep -f "[u]vicorn corretor.main:app .*--port 6061"); do kill "$pid"; done
for pid in $(pgrep -f "[x]vfb-run.*6061"); do kill "$pid"; done

rm -rf /tmp/opencode/e2e.db /tmp/opencode/e2e-evidence /tmp/opencode/e2e-*.png
```

Não apague `data/sessions/*.json` sem necessidade; eles são sensíveis e ficam
fora do Git.

## Referências

- `AGENTS.md` — fluxo de aprovação, interface e testes.
- `tests/interfaces/test_dashboard_templates.py` — regressão do alvo HTMX.
- `docs/adapters/allianz.md` — exemplo de descoberta + CSV + validação real.
