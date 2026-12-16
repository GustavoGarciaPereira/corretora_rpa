# Deploy e exposição de rede

> Este runbook cobre o mínimo de segurança para executar o painel antes da
> autenticação da Etapa 2. **Não publique o painel na internet** enquanto não
> houver autenticação e CSRF completos.

## Modo padrão (sem proxy)

O gate de loopback usa o endereço do socket (`request.client.host`). Para
manter `/sessions`, `/collect` com renovação automática e `/plugins/*/collect`
restritos à máquina local:

```bash
uv run uvicorn corretor.main:app --host 127.0.0.1 --port 8000
```

Configuração recomendada no `.env`:

```dotenv
ENVIRONMENT=production
SESSION_RENEWAL_LOCAL_ONLY=true
PANEL_ALLOWED_HOSTS=localhost,127.0.0.1,[::1]
```

Com `ENVIRONMENT=production`, `/docs`, `/redoc` e `/openapi.json` ficam
desabilitados (404). O default do `Settings` já é `production`.

O header `Host` é validado contra `PANEL_ALLOWED_HOSTS` (proteção contra DNS
rebinding). O padrão aceita apenas `localhost`, `127.0.0.1` e `[::1]`; se o
painel for acessado por um nome/IP da LAN ou por um proxy, inclua esse host
explicitamente na lista (separada por vírgulas). Hosts não listados recebem
403, inclusive em `/health`.

O app **não lê `X-Forwarded-For` por conta própria**. Um header forjado não
burla o gate; o endereço considerado é sempre o do socket.

## Permissões e segredos locais

- O app e os scripts em `tools/` aplicam `umask 077` e gravam evidências,
  `state.json`, resultados de renovação, screenshots e o banco SQLite com
  permissão `0600` (diretórios de dados `0700`).
- O startup registra aviso se `.env`, `data/` ou arquivos de sessão estiverem
  legíveis pelo grupo/outros; corrija com:

  ```bash
  chmod 600 .env senha links.txt
  find data -type d -exec chmod 700 {} +
  find data -type f -exec chmod 600 {} +
  ```

- `Settings` usa `extra="forbid"`: chaves desconhecidas no `.env` derrubam o
  startup com erro explícito (evita configuração ignorada por engano).
- O expurgo de evidências, capturas de `data/discovery` e screenshots roda no
  startup, após cada coleta e no `purge-evidence`, mesmo com o scheduler
  desligado. Screenshots de falha usam `SCREENSHOT_RETENTION_DAYS` (padrão 7
  dias); evidências e descobertas usam `EVIDENCE_RETENTION_DAYS` (padrão 90).

## Reverse proxy no mesmo host

Se houver nginx/Caddy na mesma máquina, todo request chega ao uvicorn como
`127.0.0.1`. Nesse cenário, o gate de loopback sozinho não distingue o cliente
real. Inicie o uvicorn confiando apenas no proxy local:

```bash
uv run uvicorn corretor.main:app \
  --host 127.0.0.1 --port 8000 \
  --proxy-headers \
  --forwarded-allow-ips=127.0.0.1
```

- `--forwarded-allow-ips` deve apontar **somente** para o endereço do proxy.
  Nunca use `*` em produção.
- O proxy deve sobrescrever o header, não repassar o valor enviado pelo cliente:

  ```nginx
  proxy_set_header X-Forwarded-For $remote_addr;
  proxy_set_header X-Forwarded-Proto $scheme;
  proxy_set_header Host $host;
  ```

  `$remote_addr` sobrescreve qualquer `X-Forwarded-For` enviado pelo cliente;
  evite `$proxy_add_x_forwarded_for` se o uvicorn confiar no proxy.

- Sem `--proxy-headers`, o comportamento permanece o do modo padrão (socket).
- Com proxy, o `POST /collect` e os botões de renovação continuam exigindo que
  o cliente real seja loopback (`SESSION_RENEWAL_LOCAL_ONLY=true`). Para acesso
  da equipe, espere a autenticação da Etapa 2.

## Execução contínua (systemd)

O painel não deve rodar com `--reload` nem preso a um terminal: fechar o
terminal ou alterar um arquivo derruba o processo e interrompe coletas e
renovações que estavam em memória. Use o unit de usuário em
`deploy/corretor-panel.service`:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/corretor-panel.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now corretor-panel
# mantém o serviço ativo após logout, se necessário
loginctl enable-linger "$USER"
systemctl --user status corretor-panel
journalctl --user -u corretor-panel -f
```

O unit usa `WorkingDirectory=%h/rpas/corretor`, lê `%h/rpas/corretor/.env`
(mantenha `chmod 600`) e inicia `uvicorn corretor.main:app --host 127.0.0.1
--port 8000` com `Restart=always`. Se o portal exigir navegador visível
(`BRADESCO_HEADLESS=false`), rode o serviço dentro de Xvfb/noVNC ou ajuste o
unit conforme a máquina; `BRADESCO_AUTO_LOGIN_HEADLESS=true` e
`ALLIANZ_AUTO_LOGIN_HEADLESS=true` são os padrões para servidor.

O scheduler embutido só roda com `ENABLE_SCHEDULER=true` **e** com pelo menos
um plugin `ready` cadastrado no banco. O contrário aparece em `/health`
(`warnings`, `scheduler`, `plugins`) e em `/plugins`. Use
`COLLECTION_TIMEOUT_S` (padrão 900s) para limitar o tempo de cada coleta; o
watchdog encerra também o worker de renovação ligado à coleta expirada.

## Checklist antes de expor na LAN

- [ ] `SESSION_RENEWAL_LOCAL_ONLY=true`.
- [ ] `ENVIRONMENT=production` (docs automáticas fechadas).
- [ ] `PANEL_ALLOWED_HOSTS` contém apenas os hosts legítimos (loopback e, se
  houver, o nome do proxy/LAN).
- [ ] Proxy configurado com `--proxy-headers` e `forwarded-allow-ips` restrito.
- [ ] Autenticação/CSRF da Etapa 2 concluídos antes de qualquer acesso remoto.
- [ ] `data/`, `.env`, banco e evidências fora do versionamento e com
  permissões `600`/`700`; chaves desconhecidas/legadas removidas do `.env`.
- [ ] Retenção de evidências, descobertas e screenshots validada
  (`corretor purge-evidence`).
