# Deploy e exposição de rede

> Este runbook cobre o mínimo de segurança para executar o painel. O login do
> operador (`AUTH_ENABLED=true`) é o pré-requisito para acesso remoto; sem ele,
> mantenha `PANEL_LOCAL_ONLY=true` (loopback ou VPN/SSH). `PANEL_LOCAL_ONLY=false`
> exige `AUTH_ENABLED=true`. **Nunca** exponha o painel publicamente sem login.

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
# Opcional: login do operador também em uso local
# AUTH_ENABLED=true
```

Com `ENVIRONMENT=production`, `/docs`, `/redoc` e `/openapi.json` ficam
desabilitados (404). O default do `Settings` já é `production`.

O header `Host` é validado contra `PANEL_ALLOWED_HOSTS` (proteção contra DNS
rebinding). O padrão aceita apenas `localhost`, `127.0.0.1` e `[::1]`; se o
painel for acessado por um nome/IP da LAN ou por um proxy, inclua esse host
explicitamente na lista (separada por vírgulas). Hosts não listados recebem
403, inclusive em `/health`.

Em instalação via wheel (fora do checkout), `BASE_DIR` usa `CORRETOR_HOME`
quando definido ou o diretório de trabalho atual; os scripts auxiliares são
resolvidos em `corretor/embedded_tools/`. O mesmo pacote inclui migrações
Alembic, templates e static.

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
  No mesmo fluxo, eventos/execuções além de `DATA_RETENTION_DAYS` (365) e
  pendências fechadas inativas além de `CLOSED_PENDENCY_RETENTION_DAYS` (730)
  são removidos do banco; `corretor purge-data` executa só essa parte.
- O painel é single-operator local: `POST` exige token CSRF double-submit
  (cookie `corretor_csrf` + header/campo) além da checagem de `Origin`; cada
  alteração registra `OPERATOR_NAME`, diff e motivo, e cada coleta registra a
  origem (`web`/`scheduler`/`cli`/`system`).

## Banco, migrações e backup

O SQLite roda em modo **WAL** (`PRAGMA journal_mode=WAL`) com
`busy_timeout=5000` e `foreign_keys=ON`, permitindo que o painel leia enquanto
uma coleta grava. O schema é versionado com **Alembic**; o baseline é
`0001_baseline`.

- `corretor init-db`, o startup do painel e os comandos da CLI aplicam as
  migrações pendentes (`upgrade head`). Um banco legado criado com `create_all`
  (sem `alembic_version`) recebe `stamp head` automaticamente, sem perder dados.
- Para criar uma migração nova durante o desenvolvimento:

  ```bash
  uv run alembic revision --autogenerate -m "descrição"
  uv run alembic upgrade head
  ```

- O **job diário** gera um backup consistente do SQLite (API de backup do
  SQLite) em `BACKUP_DIR` (padrão `data/backups`) depois da coleta e do
  `mark-overdue`. Backups com mais de `BACKUP_RETENTION_DAYS` (padrão 30) são
  removidos. Falha de backup é registrada em log e não derruba a coleta.
- O backup também pode ser gerado manualmente:

  ```bash
  uv run python -m corretor.cli backup
  uv run python -m corretor.cli backup /caminho/backup.db
  ```

  Os arquivos são gravados com permissão `0600` (diretório `0700`).

### Restaurar um backup

1. Pare o painel (`systemctl --user stop corretor-panel`) para não haver
   escrita concorrente.
2. Guarde o banco atual e copie o backup escolhido sobre `DATABASE_URL`
   (por exemplo `data/corretor.db`). Se houver `-wal`/`-shm` ao lado, remova-os
   antes de iniciar.
3. Corrija as permissões (`chmod 600` no arquivo, `700` no diretório) e rode
   `uv run python -m corretor.cli init-db` para confirmar que as migrações estão
   no head.
4. Suba o painel e valide `GET /health` (`status: "ok"`, `database: true`) e
   algumas pendências na tela. Guarde o backup testado e registre a data.

Teste o restore periodicamente em uma cópia temporária (nunca no banco real):
copie o arquivo `.db` para `/tmp`, abra com SQLite ou aponte `DATABASE_URL`
para a cópia e rode o painel em outra porta.

## Saúde e watchdog

- `GET /health` e `GET /healthz` respondem `200` quando `status: "ok"` e
  `503` quando o banco está fora (`status: "unavailable"`, `database: false`)
  ou há degradação (`status: "degraded"`: seguradora em `FAILED`, `PARTIAL`,
  `NEEDS_ATTENTION` ou `STALE`, ou erro de plugin). Seguradora apenas
  `NEVER_COLLECTED` gera aviso, mas não derruba o health.
- Use o health em monitor externo (systemd watchdog, cron, uptime check local)
  alarmando em `503` e em `warnings` como `scheduler_disabled`,
  `scheduler_not_running`, `no_ready_plugins` e `never_collected_insurers`.
- A coleta diária também grava backup e o watchdog de coleta encerra jobs
  acima de `COLLECTION_TIMEOUT_S`. Queda abrupta de snapshot (base ≥
  `SNAPSHOT_ANOMALY_MIN_ITEMS` e queda > `SNAPSHOT_ANOMALY_DROP_RATIO`) vira
  `PARTIAL` e bloqueia regularização automática; o evento fica no erro da run e
  na evidência JSON.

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
  o cliente real seja loopback (`SESSION_RENEWAL_LOCAL_ONLY=true`).
- Para acesso remoto autenticado, use `PANEL_LOCAL_ONLY=false` +
  `AUTH_ENABLED=true` + o host público em `PANEL_ALLOWED_HOSTS` (ver seção
  seguinte).

## Acesso remoto autenticado (ngrok/HTTPS)

Passo a passo para disponibilizar o painel por um túnel ou proxy HTTPS:

1. **Gere a credencial do operador** (nunca senha em texto):
   - keyring (recomendado): `uv run python -m corretor.cli auth set-password`
     e configure `AUTH_CREDENTIAL_SOURCE=keyring`;
   - ou env: `uv run python -m corretor.cli auth generate-env`, cole as linhas
     `AUTH_USERNAME`/`AUTH_PASSWORD_HASH`/`AUTH_SESSION_SECRET` no `.env`
     (`chmod 600`) e use `AUTH_CREDENTIAL_SOURCE=env`.
2. **Configure o `.env`**:
   ```dotenv
   AUTH_ENABLED=true
   AUTH_USERNAME=operador
   AUTH_CREDENTIAL_SOURCE=keyring
   AUTH_SESSION_TTL_MINUTES=120
   AUTH_LOGIN_MAX_ATTEMPTS=5
   AUTH_LOGIN_LOCKOUT_SECONDS=300
   PANEL_LOCAL_ONLY=false
   PANEL_ALLOWED_HOSTS=localhost,127.0.0.1,[::1],SEU-DOMINIO.ngrok-free.app
   SESSION_RENEWAL_LOCAL_ONLY=true
   ```
   `PANEL_ALLOWED_HOSTS` deve conter **apenas** o domínio do túnel; nunca use
   `*`. `PANEL_LOCAL_ONLY=false` sem `AUTH_ENABLED=true` derruba o startup.
3. **Suba o uvicorn atrás do proxy** confiando só no agente local, para que o
   cookie saia `Secure` e o HSTS seja emitido em HTTPS:
   ```bash
   uv run uvicorn corretor.main:app --host 127.0.0.1 --port 8000 \
     --proxy-headers --forwarded-allow-ips=127.0.0.1
   ```
   Se o serviço systemd for usado, ajuste o `ExecStart` com essas duas flags.
4. **Suba o túnel** (ex.: `ngrok http 8000`) e compartilhe apenas a URL HTTPS.
   O `/login` pede usuário/senha; o cookie de sessão é `HttpOnly`,
   `SameSite=Lax` e `Secure`. `/health` e `/healthz` continuam públicos (para
   sondas), o resto exige sessão.
5. **Encerre o túnel** ao terminar e, se quiser voltar ao modo local, defina
   `PANEL_LOCAL_ONLY=true` e `AUTH_ENABLED=false` (ou mantenha o login ativo).

Limitações conhecidas nesse modo: quem estiver autenticado é o operador pleno
(pode alterar status; `SESSION_RENEWAL_LOCAL_ONLY=true` continua bloqueando
`/sessions`/renovação para clientes remotos reais); o rate limit de login é em
memória, por cliente, e reinicia com o processo. Trocar a senha invalida todas
as sessões por causa da versão da credencial no token.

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
--port 8000` com `Restart=always`. O `ExecStart` roda sob `xvfb-run`
(`-screen 0 1440x900x24`) para que os adapters que usam Chrome em modo
visível (`BRADESCO_HEADLESS=false`, `ALLIANZ_HEADLESS=false`) funcionem sem
janela no desktop. Para renovação manual interativa, use o navegador no
display real do operador (`DISPLAY=:0 uv run python tools/renew_*.py ...`) ou
exponha o Xvfb via noVNC; `BRADESCO_AUTO_LOGIN_HEADLESS=true` e
`ALLIANZ_AUTO_LOGIN_HEADLESS=true` são os padrões para servidor.

Os logs do serviço saem em JSON estruturado com `request_id` quando
`LOG_FORMAT=json` (padrão), incluindo método, rota, status e duração;
`journalctl --user -u corretor-panel -f` mostra os registros. Use
`LOG_FORMAT=text` apenas para leitura humana/local. Workers de renovação
recebem allowlist de ambiente (sem herdar segredos não usados).

O scheduler embutido só roda com `ENABLE_SCHEDULER=true` **e** com pelo menos
um plugin `ready` cadastrado no banco. O contrário aparece em `/health`
(`warnings`, `scheduler`, `plugins`) e em `/plugins`. Use
`COLLECTION_TIMEOUT_S` (padrão 900s) para limitar o tempo de cada coleta; o
watchdog encerra também o worker de renovação ligado à coleta expirada.

## Checklist antes de expor na LAN/internet

- [ ] `AUTH_ENABLED=true` com credencial configurada (`corretor auth status`).
- [ ] `SESSION_RENEWAL_LOCAL_ONLY=true`.
- [ ] `ENVIRONMENT=production` (docs automáticas fechadas).
- [ ] `PANEL_ALLOWED_HOSTS` contém apenas os hosts legítimos (loopback e, se
  houver, o domínio do proxy/túnel).
- [ ] Proxy configurado com `--proxy-headers` e `forwarded-allow-ips` restrito.
- [ ] CSRF double-submit ativo em todos os `POST` (inclui `/login` e `/logout`).
- [ ] `data/`, `.env`, banco e evidências fora do versionamento e com
  permissões `600`/`700`; chaves desconhecidas/legadas removidas do `.env`.
- [ ] Retenção de evidências, descobertas e screenshots validada
  (`corretor purge-evidence`).
