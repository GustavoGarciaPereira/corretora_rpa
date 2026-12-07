#!/usr/bin/env bash
# Executa a coleta do Bradesco em um display virtual (Xvfb), sem abrir janela.
#
# O portal rejeita headless, então o Chrome continua "headed" para o portal,
# mas renderiza no display virtual. A sessão precisa estar válida: renove em
# /sessions (ou com tools/renew_bradesco.py) e rode este script em seguida.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export BRADESCO_HEADLESS=false
# Se o auto-login for acionado, ele também roda no display virtual.
export BRADESCO_AUTO_LOGIN_HEADLESS=false

exec xvfb-run -a -s "-screen 0 1440x900x24" \
  uv run python -m corretor.cli collect bradesco
