#!/usr/bin/env bash
# Sobe o painel (uvicorn) em um display virtual (Xvfb).
#
# O painel continua acessível pelo navegador normal em http://127.0.0.1:8001
# (ou na porta definida em PORT). Os Chrome do Playwright (botão
# "Coletar agora", scheduler e auto-login) rodam no display virtual, sem abrir
# janela na sua tela.
#
# Como o /sessions também abriria o Chrome no display virtual, faça a
# renovação manual em outro terminal, no display real:
#   DISPLAY=:0 uv run python tools/renew_bradesco.py \
#     --state data/sessions/bradesco.json \
#     --result data/sessions/bradesco-renewal.json \
#     --url "https://wwwn.bradescoseguros.com.br/pnegocios2/wps/portal/portaldenegociosnovo/" \
#     --timeout 600
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export BRADESCO_HEADLESS=false
export BRADESCO_AUTO_LOGIN_HEADLESS=false

PORT="${PORT:-8001}"

exec xvfb-run -a -s "-screen 0 1440x900x24" \
  uv run uvicorn corretor.main:app --host 127.0.0.1 --port "$PORT"
