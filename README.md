# Corretor RPA

Monitoramento diário de **parcelas pendentes** nas seguradoras, com painel
consolidado, workflow de tratamento e arquitetura plug-and-play para novos
portais.

> **Status:** Etapa 0 concluída; operação real em andamento (**single-operator
> local** decidido em 2026-12-19). Painel FastAPI + Jinja/HTMX, loader de
> plugins, adapter demo, CLI e testes verdes. **Bradesco**
> e **Allianz** foram promovidos para `ready` em 2026-12-19 após coletas reais
> `SUCCESS` (Bradesco: 6 itens/1 novo; Allianz: 5 itens/4 novos); os próximos
> dias úteis ficam em sombra monitorada. CSRF, auditoria com ator/diff/origem e
> retenção LGPD do banco/eventos estão ativos. A página `/sessions` mostra o status e
> permite **renovar a sessão pelo navegador**, salvando o `state.json`
> automaticamente. A coleta automática roda em dias úteis (com
> `ENABLE_SCHEDULER=true`), distingue `PARTIAL` por fonte, bloqueia regularização
> em massa por anomalia de snapshot, expurga evidências após 90 dias, gera
> backup diário do SQLite e restringe `/sessions` ao loopback. Há **login
> opcional do operador** (`AUTH_ENABLED=true`; senha em hash no env/keyring,
> sessão assinada e rate limit) para acesso remoto autenticado (ex.: ngrok com
> HTTPS). **Próximo marco:** completar a sombra monitorada e validar os termos
> de uso antes de ampliar cobertura.

## Documentos

| Documento | Conteúdo |
|---|---|
| [`docs/PRD.md`](docs/PRD.md) | Fonte da verdade de produto: problema, escopo, regras, critérios de aceitação e UX |
| [`docs/PLANO.md`](docs/PLANO.md) | Passo a passo de execução, estimativas e critérios de aceite por etapa |
| [`docs/BACKLOG-INTEGRACOES.md`](docs/BACKLOG-INTEGRACOES.md) | Backlog de integração das plataformas de seguradoras: ondas, critérios e checklist por portal |
| [`AGENTS.md`](AGENTS.md) | Guia de engenharia: Clean Architecture, plugins, segurança e convenções |
| [`docs/UX-REVIEW.md`](docs/UX-REVIEW.md) | Revisão de UX/UI e plano de melhorias para múltiplas seguradoras |
| [`docs/DEPLOY.md`](docs/DEPLOY.md) | Runbook de exposição de rede, proxy reverso e checklist de segurança |

## O problema

Hoje a equipe entra diariamente no portal de cada seguradora (4–5 cliques por
consulta) para verificar parcelas pendentes. O controle é fragmentado e manual;
uma parcela não percebida pode deixar o cliente sem cobertura e gerar perda de
comissão.

## A solução

- Coleta automática diária, **somente leitura**, nas seguradoras ativas.
- Painel único com seguradora, segurado, apólice, ramo, parcela, vencimento,
  valor, produtor e status.
- Destaque de pendências novas, a vencer e vencidas.
- Separação entre **Parcelas** (apólices emitidas) e **Propostas** (1ª parcela/
  CCB aguardando emissão), com filtro por tipo.
- **Visão planilha** (`/planilha`) e exportação CSV no formato do controle
  operacional: Data Ação, CIA, Tipo, Segurado, Ramo, Forma Pagto, Vencimento,
  Parcela, Vigência Ajustada, Ação, Produtor, Novo Venc., Data Limite e Status.
- **Conexões** (`/sessions`) com status por portal e botão **Renovar conexão
  agora**: abre o navegador, espera o login manual, salva o `state.json` e
  atualiza o status. Se a coleta falhar por conexão expirada, o painel mostra um
  aviso amigável e oferece reconectar; os detalhes ficam em Coletas.
- Workflow: Detectada → Em análise → Avisada → Regularizada / Vencida / Descartada,
  com filtro por produtor no painel/planilha/CSV e **ações em lote** (selecionar
  pendências e aplicar status; descartar exige motivo).
- Status de saúde da coleta por seguradora — falha nunca vira “sem pendências”.
- **Atualizações pendentes**: o painel mostra o estado de cada seguradora (não
  atualizada, atualização parcial, dados desatualizados, sem atualização), o
  resumo amigável e uma ação por seguradora; os detalhes técnicos ficam em
  Coletas. As pills filtram o painel e a fila abre por padrão com pendências
  abertas.
- **Relatórios de gestão** (`/relatorios`): aging por faixa de atraso
  (a vencer, vence hoje, 1–7, 8–30, 31–60, acima de 60 dias), valor em aberto e
  em atraso, totais por seguradora e por produtor, filtros por seguradora,
  produtor e tipo, e exportação CSV (`/export-relatorio.csv`).
- **Resumo operacional** (`/digest` e `/digest.txt`): digest interno com
  situação do scheduler, alertas de coleta/sessão/banco e contagem de
  pendências por seguradora; o `.txt` é próprio para copiar no chat/relatório
  interno.
- A coleta manual roda em background: o painel responde na hora, exibe o
  progresso e atualiza os dados quando o job termina.
- Novas seguradoras entram como **plugins**, sem alterar o núcleo.

## Arquitetura

Clean Architecture com dependências apontando para dentro:

```
interfaces (FastAPI/Jinja/HTMX, CLI)
        ↓
application (casos de uso, normalização, diff)
        ↓
domain (entidades, enums, portas)
        ↑
infrastructure (SQLAlchemy, arquivos, plugins, scheduler)
```

- `domain/`: entidades, enums, erros e contratos. Sem IO.
- `application/`: coleta, diff, atualização de pendências e DTOs.
- `infrastructure/`: banco, evidências, configuração, loader de plugins e
  composition root (`container.py`).
- `interfaces/`: painel web e CLI.
- `plugins/`: adapters de seguradoras, descobertos em runtime.

### Estrutura

```
src/corretor/
  domain/
    entities/       # uma classe por arquivo
    enums/
    errors/
    ports/
  application/
    dto/            # um DTO por arquivo
    ports/
    logic/          # normalização e diff (funções puras)
    services/       # CollectionService, PendencyService
  infrastructure/
    config/
    clock/
    persistence/
      models/       # um model ORM por arquivo
    evidence/
    plugins/
    container.py
  interfaces/
    web/
      routes/       # um módulo de rotas por domínio
      templates/
      static/
    cli.py
  plugins/
    demo/
    bradesco/
      manifest.yaml
      plugin.py
      adapter.py
      mapping.py
    _template/      # modelo para nova seguradora (ignorado pelo loader)
  main.py
tests/
  application/
  interfaces/
  plugins/
docs/
  PRD.md
  PLANO.md
  adapters/bradesco.md
```

Convenção: **uma classe por arquivo**, arquivos do mesmo domínio na mesma
pasta e `__init__.py` reexportando os nomes públicos.

## Como adicionar uma seguradora (plug-and-play)

1. Gere o plugin a partir do modelo:
   `uv run python -m corretor.cli plugin new <slug> --name "Nome da Seguradora"`
   (use `--session` para portais com login; `--dir` aponta outro diretório de
   plugins, que precisa estar em `PLUGIN_PATHS`).
2. Ajuste `manifest.yaml` (`slug`, `name`, `version`, `status`). Para portais
   com login, preencha o bloco `session` (caminho do estado, URL de
   login, scripts de renovação/auto-login, marcadores de worker, provedor de
   credenciais, source `keyring`/`env`, chaves de ambiente, textos do comando
   manual e `auto_login_enabled`/timeouts/cooldown). O gerenciador de renovação
   genérico usa esse bloco e aceita override por variáveis `SLUG_*`/settings.
   As chaves de configuração do adapter entram no bloco `config` do manifest
   (com `secret_config` para valores sensíveis, sem valor padrão); o `Settings`
   do núcleo só contém opções globais e rejeita chaves que não estejam
   declaradas nos manifests. Credenciais no keyring são genéricas
   (`corretor credentials set <slug>`).
3. Implemente `fetch_pending() -> list[RawInstallment]` em `adapter.py` (o
   `plugin.py` já expõe `create_adapter(manifest, context)`).
4. Garanta que a coleta devolva um **snapshot completo** e levante
   `AdapterError` em caso de falha/parse parcial.
5. Rode `uv run python -m corretor.cli plugin check <slug>` — o mesmo
   checklist de prontidão aparece no cartão de `/plugins` (manifesto, contrato,
   somente leitura, imports proibidos, sessão/scripts/credenciais). Rode
   `pytest` e reinicie a aplicação; depois de coletas reais `SUCCESS`, mude
   `status` para `ready`.

Nenhuma mudança em `domain`, `application` ou `infrastructure` é necessária.

## Descoberta de portais (Playwright)

Antes de implementar um adapter real, use o script de descoberta assistida.
Ele abre o portal em um navegador visível, espera o **login manual** e captura
URL final, frames, chamadas de rede, screenshot, HTML e trace.

```bash
uv run --python 3.12 --with playwright python tools/discover_portal.py --slug bradesco
```

- O script **não lê senha**, `links.txt` ou o arquivo `senha`.
- As capturas vão para `data/discovery/<slug>/<timestamp>/`, que é ignorado
  pelo Git.
- Preencha `docs/adapters/<slug>.md` com o caminho e os endpoints observados.

Detalhes em [`tools/README.md`](tools/README.md).

## Bradesco

Há dois caminhos:

1. **API oficial:** `POST /pendentes` com OAuth2/JWT, sem navegador e sem
   captcha. O adapter está pronto, mas o onboarding/credenciais da Bradesco
   seguem em **standby** por burocracia comercial. Detalhes em
   [`docs/adapters/bradesco-api.md`](docs/adapters/bradesco-api.md).
2. **Fallback HTML (em uso):** Propostas Pendentes via sessão salva do
   Playwright, mais Parcelas em Atraso opcional
   (`BRADESCO_COLLECT_PARCELAS=true`). A renovação é assistida em `/sessions`.

O modo é escolhido por `BRADESCO_MODE=auto|api|html`. Em `auto`, usa a API
quando as credenciais estão configuradas; caso contrário, usa o HTML. Nenhuma
senha do portal fica no projeto; o segredo da API deve vir do cofre/keyring.

A coleta automática do scheduler considera apenas plugins `ready`; Bradesco e
Allianz estão `ready` desde 2026-12-19. Plugins em `discovery` ficam fora da
rotina diária, mas o botão global **Atualizar dados** os inclui na coleta
manual. A coleta manual por slug continua permitida para homologação. Com
Propostas e Parcelas habilitadas, uma falha em uma fonte gera `PARTIAL` e não
regulariza pendências do tipo que não foi verificado.

Para demonstração, a página **Seguradoras** (`/plugins`) tem o botão
**Coletar agora** por seguradora. Ele também funciona para plugins em
`discovery`, roda em background e tenta renovar a sessão automaticamente antes
de repetir a coleta.

### Login automático em background

Com as credenciais no cofre, a página `/sessions` mostra **Tentar login
automático**:

```bash
uv run python -m corretor.cli credentials set bradesco
```

O comando pede o CNPJ/login da corretora (primeira página), o CPF do usuário
(segunda página) e a senha (sem eco), gravando no **keyring** do sistema. O
backend tenta preencher as duas etapas em background e, se conseguir, salva o
`state.json` automaticamente. O caminho recomendado é o keyring; a fonte `env`
existe para injeção via Vault e, em ambiente local, pode ler um `.env`
gitignored com permissão `600`. Nunca commite o `.env`.

Na fonte `env`, a primeira página usa **`BRADESCO_LOGIN`** (CNPJ/login da
corretora) e a segunda usa **`BRADESCO_LOGIN_USER`** (CPF do usuário).
`BRADESCO_LOGIN_PASSWORD` é a senha. Se uma das identificações faltar, a outra
é usada como fallback. O worker normaliza CNPJ/CPF para dígitos, fecha o banner
de cookies por texto e espera a transição para a tela de CPF/senha.

Para acompanhar o navegador e permitir que você conclua o login se o fluxo
automático parar, use:

```env
BRADESCO_AUTO_LOGIN_HEADLESS=false
BRADESCO_AUTO_LOGIN_MANUAL_FALLBACK_S=300
```

O navegador fica aberto pelo tempo configurado; se a área logada aparecer, o
`state.json` é salvo automaticamente. Isso exige `DISPLAY` (máquina do operador
ou Xvfb/noVNC).

A página `/sessions` também tem **Forçar expiração da sessão**: ela remove o
`state.json` local para testar o fluxo de renovação sem esperar o portal expirar.

Além do botão, a **coleta automática e o “Atualizar dados”** tentam renovar a
sessão sozinhos quando ela expira. No painel, o `POST /collect` responde na
hora e a coleta roda em **background**; o status é atualizado por polling de
`/collection/status/{job_id}` e o dashboard é recarregado quando o job termina.
Só um job de coleta roda por vez; após uma falha, novas tentativas automáticas
aguardam o cooldown (`BRADESCO_AUTO_LOGIN_COOLDOWN_S`, padrão 300s). O worker
também falha rápido quando o layout esperado não aparece, gravando URL, título
e screenshot para diagnóstico.

Se o Bradesco exigir **reCAPTCHA/MFA**, o sistema não contorna: marca o status
`captcha` e oferece **Renovar manualmente**. Para Vault, use
`BRADESCO_CREDENTIAL_SOURCE=env` e injete `BRADESCO_LOGIN` (CNPJ),
`BRADESCO_LOGIN_USER` (CPF) e `BRADESCO_LOGIN_PASSWORD` no processo, sem
commitar.

> Validar os termos de uso e a política de segurança da corretora antes de
> armazenar credenciais do portal. O método mais seguro continua sendo a API
> oficial, quando liberada.

```bash
# 1. gere a sessão com login manual
uv run --python 3.12 --with playwright python tools/discover_portal.py --slug bradesco

# 2. copie o state.json da captura para o caminho configurado
cp data/discovery/bradesco/<timestamp>/state.json data/sessions/bradesco.json

# 3. colete
uv run python -m corretor.cli collect bradesco
```

O manifest está com `status: ready` desde 2026-12-19; o plugin entra na rotina
automática quando `ENABLE_SCHEDULER=true`. Se a sessão expirar, a execução fica
`AGUARDANDO_INTERVENCAO` e é preciso refazer o login (ou usar o login
automático configurado). Detalhes em
[`docs/adapters/bradesco.md`](docs/adapters/bradesco.md).

## Stack

- Python 3.12 + `uv`
- FastAPI + Jinja2 + HTMX (vendorizado)
- SQLAlchemy 2.0 + SQLite (WAL) + Alembic
- Pydantic v2 + pydantic-settings + PyYAML
- APScheduler
- pytest + ruff
- Playwright (opcional, extra `rpa`)
- CI em GitHub Actions (`.github/workflows/ci.yml`)

## Setup

```bash
uv venv --python 3.12
uv pip install -e ".[dev,rpa]"
cp .env.example .env

uv run python -m corretor.cli init-db
uv run python -m corretor.cli seed
uv run uvicorn corretor.main:app --reload
```

Acesse `http://127.0.0.1:8000`. Para operação contínua (sem `--reload`, com
reinício automático e scheduler), use o unit `deploy/corretor-panel.service`
descrito em [`docs/DEPLOY.md`](docs/DEPLOY.md).

O pacote instalável (`uv build` → `pip install dist/*.whl`) inclui migrações,
templates, static e os scripts auxiliares de renovação/login em
`corretor/embedded_tools/`. Fora do checkout, os dados ficam em
`CORRETOR_HOME` (ou no diretório atual se não definido):

```bash
uv build
pip install dist/corretor_rpa-*.whl
CORRETOR_HOME=/var/lib/corretor corretor init-db
```

### Comandos úteis

```bash
uv run python -m corretor.cli collect all
uv run python -m corretor.cli collect bradesco
uv run python -m corretor.cli mark-overdue
uv run python -m corretor.cli purge-evidence
uv run python -m corretor.cli backup
uv run python -m corretor.cli plugins
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
```

O banco é migrado com Alembic no `init-db`/startup (baseline `0001_baseline`)
e o job diário gera backup do SQLite em `BACKUP_DIR`. Os procedimentos de
migração, backup e restore estão em [`docs/DEPLOY.md`](docs/DEPLOY.md).

### Configuração (`.env`)

`ENVIRONMENT` (padrão `production`), `PANEL_ALLOWED_HOSTS`, `DATABASE_URL`, `EVIDENCE_DIR`, `DISCOVERY_DIR`, `EVIDENCE_RETENTION_DAYS`, `SCREENSHOT_RETENTION_DAYS`,
`ENABLE_SCHEDULER`, `SCHEDULER_HOUR`, `SCHEDULER_MINUTE`, `SCHEDULER_DAYS`,
`TIMEZONE`, `STALE_AFTER_HOURS`, `PLUGIN_PATHS`, `SEED_DEMO`,
`BACKGROUND_COLLECTION_ENABLED`, `COLLECTION_TIMEOUT_S` (watchdog da coleta,
padrão 900s), `SNAPSHOT_ANOMALY_MIN_ITEMS` (padrão 4),
`SNAPSHOT_ANOMALY_DROP_RATIO` (padrão 0.5), `DATA_RETENTION_DAYS` (padrão 365
para eventos/execuções), `CLOSED_PENDENCY_RETENTION_DAYS` (padrão 730 para
pendências fechadas inativas), `OPERATOR_NAME` (ator padrão da auditoria),
`BACKUP_DIR` (padrão `data/backups`), `BACKUP_RETENTION_DAYS` (padrão 30),
`LOG_LEVEL`, `LOG_FORMAT` (`json` padrão com request-id; `text` para leitura
humana), `AUTH_ENABLED`, `AUTH_USERNAME`, `AUTH_CREDENTIAL_SOURCE`,
`AUTH_PASSWORD_HASH`, `AUTH_SESSION_SECRET`, `AUTH_KEYRING_SERVICE`,
`AUTH_KEYRING_USERNAME`, `AUTH_SESSION_TTL_MINUTES`,
`AUTH_LOGIN_MAX_ATTEMPTS`, `AUTH_LOGIN_LOCKOUT_SECONDS`,
`SESSION_RENEWAL_LOCAL_ONLY`, `BRADESCO_STATE_PATH`, `BRADESCO_ENDPOINT`,
`BRADESCO_PROPOSALS_ENDPOINT`, `BRADESCO_COLLECT_PARCELAS`,
`BRADESCO_COLLECT_PROPOSALS`, `BRADESCO_HEADLESS`, `BRADESCO_TIMEOUT_MS`,
`BRADESCO_MODE`, `BRADESCO_API_BASE_URL`, `BRADESCO_API_TOKEN_URL`,
`BRADESCO_API_CLIENT_ID`, `BRADESCO_API_CLIENT_SECRET`,
`BRADESCO_API_SECRET_SOURCE`, `BRADESCO_API_KEYRING_SERVICE`,
`BRADESCO_API_KEYRING_USERNAME`, `BRADESCO_API_CNPJ_PROVEDOR`,
`BRADESCO_API_CPF_CNPJ_CORRETOR`, `BRADESCO_API_TOKEN_EXTRA`,
`BRADESCO_API_CERT_PATH`, `BRADESCO_API_KEY_PATH`, `BRADESCO_API_CA_BUNDLE`,
`BRADESCO_LOGIN`, `BRADESCO_LOGIN_URL`, `SESSION_RENEWAL_ENABLED`,
`SESSION_RENEWAL_TIMEOUT_S`.

## Segurança e LGPD

> O botão de renovação abre um navegador na máquina onde o servidor roda. Não
> exponha a aplicação publicamente (ngrok etc.) sem login autenticado
> (`AUTH_ENABLED=true`) e host específico em `PANEL_ALLOWED_HOSTS`; siga o
> [`docs/DEPLOY.md`](docs/DEPLOY.md).

- **Login do operador** (`AUTH_ENABLED=true`): credencial única, senha em hash
  scrypt e segredo de sessão no env ou keyring
  (`corretor auth generate-env` / `corretor auth set-password`), cookie de
  sessão assinado `HttpOnly`/`SameSite=Lax`/`Secure` em HTTPS, logout no topo,
  rate limit de tentativas (429 + `Retry-After`) e proteção de todas as rotas
  exceto `/health`, `/healthz`, `/login`, `/static/*` e `/favicon.ico`. Trocar
  a senha invalida sessões antigas. Desligado por padrão; local-only continua
  exigindo loopback, e `PANEL_LOCAL_ONLY=false` exige `AUTH_ENABLED=true`.

- **Nunca** leia o arquivo `senha` nem copie credenciais de `links.txt` para o
  projeto.
- Segredos apenas em variáveis de ambiente/cofre; `.env` e `data/` não vão para
  o Git.
- Dados de segurados são pessoais: seeds e fixtures são fictícios. O domínio
  não persiste CPF; nomes e demais dados necessários ficam nas evidências,
  expurgadas após `EVIDENCE_RETENTION_DAYS` (padrão 90 dias), junto com
  capturas de `data/discovery`. Screenshots de falha do login/renewal têm
  retenção curta (`SCREENSHOT_RETENTION_DAYS`, padrão 7 dias) e não são
  capturados depois de credenciais digitadas. O expurgo roda no startup, após
  cada coleta e no `purge-evidence`, mesmo com o scheduler desligado. Quando
  um CPF chegar à UI, use o filtro `mask_cpf` (`123.***.***-01`).
- **Logs estruturados:** em `LOG_FORMAT=json` (padrão) cada linha é JSON com
  timestamp, nível, logger, mensagem, `request_id` e campos de requisição;
  `X-Request-ID` é aceito quando seguro (8–64 chars `[A-Za-z0-9._-]`) ou gerado
  e devolvido no header. Workers de renovação recebem apenas allowlist de env
  (`PATH`/`DISPLAY`/`DBUS` etc. e credenciais só quando a fonte é `env`).
- `.env`, banco, evidências, sessões e screenshots são gravados com permissão
  privada (`0600`/`0700`), com `umask 077` no app e nos scripts; o startup
  avisa se encontrar permissões abertas. `.env` não aceita chaves
  desconhecidas.
- O painel é **local-only por padrão**. O header `Host` também é validado
  contra `PANEL_ALLOWED_HOSTS` (padrão `localhost,127.0.0.1,[::1]`), o que
  bloqueia DNS rebinding; inclua explicitamente o host do proxy/LAN se
  necessário.
- `/sessions`, as rotas de renovação e qualquer `POST` com renovação automática
  exigem **loopback** por padrão (`SESSION_RENEWAL_LOCAL_ONLY=true`). O gate
  vale para `POST /collect`, `POST /collect/{slug}` e
  `POST /plugins/{slug}/collect` quando `auto_renew=true`.
- `POST` de mudança de estado com `Origin` de outro site é rejeitado (403) e
  exige token CSRF double-submit (cookie `corretor_csrf` + `X-CSRF-Token` ou
  campo `csrf_token` em formulários comuns). O token aparece no meta
  `csrf-token` e é enviado automaticamente pelo JS do HTMX.
- Com `ENVIRONMENT=production` (padrão), `/docs`, `/redoc` e
  `/openapi.json` ficam desabilitados. Atrás de proxy reverso, siga o
  [`docs/DEPLOY.md`](docs/DEPLOY.md) (`--proxy-headers` +
  `--forwarded-allow-ips` restrito ao proxy).
- Erros persistidos/exibidos redigem parâmetros sensíveis de URL
  (`token`, `session`, `code`, `auth` etc.). A CSP não usa `'unsafe-inline'`
  nem domínios externos; scripts e estilos ficam em `static/`.
- Exportações CSV neutralizam células iniciadas por `=`, `+`, `-`, `@` e a
  busca textual escapa `%`/`_`; `boleto_url` só aceita `http(s)`.
- **Auditoria:** toda alteração de tratamento registra ator, diff dos campos e
  motivo; toda coleta registra origem (`web`, `scheduler`, `cli`, `system`) em
  `collection_runs` e nos eventos gerados pelo diff. O ator padrão vem de
  `OPERATOR_NAME` (operação single-operator local).
- **Retenção LGPD:** evidências seguem `EVIDENCE_RETENTION_DAYS`; eventos e
  execuções antigas são expurgados por `DATA_RETENTION_DAYS` (365) e
  pendências fechadas inativas por `CLOSED_PENDENCY_RETENTION_DAYS` (730) no
  startup, na coleta diária e no `purge-evidence`. `purge-data` está
  disponível na CLI.
- A solução é read-only: não paga, não emite boleto e não altera apólices.
- Não contorna MFA/captcha; quando necessário, a coleta aguarda intervenção
  humana.

## Roadmap

| Fase | Entrega |
|---|---|
| 0 | **Concluída:** Clean Architecture + plugins + adapter demo + painel + CLI + testes |
| 1 | **Bradesco em produção assistida:** modo sombra, promoção a `ready`, dias úteis, `PARTIAL`, retenção de evidências e proteção do `/sessions` |
| 2 | Operação diária e segurança: autenticação/papéis, watchdog com alerta, digest e workflow auditável |
| 3 | Cobertura e resiliência: Allianz, receita declarativa, testes de mutação e Porto |
| 4 | Infraestrutura: Alembic/Postgres/Docker, backup, métricas e deploy |
| 5 | Integração com ERP/CRM via API/webhook idempotente |
