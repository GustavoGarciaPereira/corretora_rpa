# AGENTS.md — Corretor RPA

## 0. Fluxo de trabalho (aprovação antes do commit)

- Nenhuma alteração é commitada sem **aprovação explícita** do contratante.
- Antes de pedir aprovação, o agente roda `pytest`, `ruff check` e
  `ruff format --check` e apresenta um resumo do diff e os comandos executados.
- Mudanças de UI/HTMX também passam pelo E2E da skill `corretor-e2e`, sempre
  com banco temporário; nunca no banco real.
- O contratante revisa o diff, roda os testes e responde **“ok”**.
- Só depois do “ok” o commit é feito; se o contratante preferir, ele mesmo
  commita.

## 1. Visão geral

Automação para uma corretora de seguros monitorar **parcelas pendentes** nos
portais das seguradoras e consolidar tudo em um painel único.

**Dor:** todos os dias alguém entra no portal de cada seguradora (4–5 cliques
por portal) para verificar parcelas pendentes; não há visão consolidada e uma
parcela esquecida pode deixar o cliente sem cobertura e gerar perda de comissão.

**Objetivo do MVP:** coletar diariamente (somente leitura), normalizar, detectar
novidades, listar no painel e registrar evidências. Alertas externos e
integração com ERP/CRM ficam para fases posteriores.

**Estado em 2026-12-10:** etapa 0 concluída; etapa 1 em andamento. Painel
FastAPI + Jinja/HTMX, loader de plugins, adapter demo, CLI e testes verdes. O
plugin Bradesco tem **adapter da API oficial** de Propostas Pendentes
(OAuth2/JWT), mas o onboarding comercial está em **standby**; a operação usa o
**fallback HTML** com sessão assistida. A fonte principal de **Parcelas em
Atraso** passou a ser a **Consulta Expressa → Prestações Pendentes**,
consolidada, com janela de **90 dias**; a coleta ramo a ramo e as Propostas
ficam desativadas por padrão (`BRADESCO_COLLECT_PARCELAS=true`,
`BRADESCO_COLLECT_PROPOSALS=false`). A fonte consolidada foi validada
tecnicamente em 2026-12-06 (`SUCCESS`, 4 itens, idempotente); o dia 1 da
sombra, em 2026-12-07, coletou pelo `/plugins` com `SUCCESS`, 4 itens,
0 novos/0 resolvidos. O modal de
expiração de senha e a paginação em “PRÓXIMA PÁGINA” foram tratados. O plugin
**Allianz** foi implementado em 2026-12-10 como `discovery`: a fonte é o CSV
de **Parcelas Inadimplentes** (`GerarArquivoServlet`), com iteração por
`Ramo`/`Ramo BR`; a validação real deu `SUCCESS` com 3 itens e a repetição foi
idempotente (0 novas/0 resolvidas). O alvo HTMX `#dashboard-content` foi
corrigido para `innerHTML` e o fluxo E2E (filtros, detalhe, status, exportação,
plugins e health) foi validado em banco temporário. O Bloco 1 de confiabilidade
foi entregue: SQLite em WAL/`busy_timeout` com Alembic (baseline
`0001_baseline`, carimbando banco legado), backup automático no job diário e
CLI `backup`, guarda de anomalia de snapshot (`PARTIAL` bloqueia regularização
em massa), `/health` com 503 real para banco fora/degradado, evidência de erro
separada sem sobrescrever o JSON bruto, filtro `VENCIDAS` incluindo status
`VENCIDA`, remoção do LIMIT 1000 e registro automático de seguradoras com
sessão no startup de produção. CI mínimo em `.github/workflows/ci.yml`. A página
`/sessions` permite renovação
manual e **tentativa de login automático** com credenciais no keyring/Vault; se
houver captcha/MFA, cai no manual. A coleta automática respeita o status do
manifest, roda em dias úteis, distingue `PARTIAL` por fonte, expira evidências
após `EVIDENCE_RETENTION_DAYS` (padrão 90 dias) e restringe `/sessions` ao
loopback. Em 2026-12-19 os dois plugins foram promovidos para `ready` após
coletas reais `SUCCESS` (Bradesco: 6 itens/1 novo; Allianz: 5 itens/4 novos);
a operação deve rodar com `ENABLE_SCHEDULER=true` e o unit systemd em Xvfb.
**Próximo marco:** completar os 5 dias úteis de sombra monitorada com o
agendador ativo e validar os termos de uso (Etapas 1 e 3 do `docs/PLANO.md`).

**Fora de escopo (não implementar sem pedido explícito):**

- pagar, emitir boleto, cancelar apólice ou qualquer ação financeira;
- burlar captcha, MFA ou mecanismos anti-bot;
- contornar termos de uso dos portais;
- notificar clientes por WhatsApp/e-mail/SMS nesta versão;
- integração bidirecional com ERP/CRM nesta versão.

## 2. Documentos de referência

| Documento | Papel |
|---|---|
| `docs/PRD.md` | **Fonte da verdade de produto**: problema, escopo, regras, critérios de aceitação e UX |
| `docs/V1.md` | Escopo congelado da v1, critério objetivo de saída e backlog pós-v1 |
| `docs/PLANO.md` | Passo a passo de execução, entregas, estimativas e critérios de aceite por etapa |
| `docs/BACKLOG-INTEGRACOES.md` | Backlog de integração das plataformas de seguradoras, com habilitadores, ondas e checklist de onboarding |
| `docs/RECEITAS.md` | Formato e operação de receitas declarativas (`mode: recipe`) para plugins DOM |
| `AGENTS.md` | Guia de engenharia: arquitetura, convenções, segurança e comandos |
| `.opencode/skills/corretor-e2e/SKILL.md` | Procedimento de E2E/Playwright: painel, banco temporário, login manual, HTMX e limpeza |
| `ideia_fluxo.txt` | Contexto original da dor (histórico) |
| `links.txt` | Portais e acessos — **sensível, não copiar para código/docs** |
| `senha` | **NUNCA abrir, ler, copiar ou imprimir** |

Em caso de conflito, o `docs/PRD.md` define **o quê/porquê**; este arquivo
define **como** implementar com segurança.

## 3. Regras de segurança (invioláveis)

- **NUNCA abrir, ler, copiar ou imprimir o arquivo `senha`.**
- **NUNCA** colocar credenciais de `links.txt` em código, templates, testes,
  logs, docs ou commits. `links.txt` contém login e usuário — é dado sensível.
- Credenciais de login automático do portal só podem ficar no keyring/Vault.
  Nunca em `.env` commitado, SQLite, argumentos de linha de comando ou logs.
  Validar termos de uso antes de habilitar.
- **NUNCA** commitar `.env`, banco, evidências ou dumps. Segredos vivem em
  variáveis de ambiente / cofre; no código, apenas referências.
- **Operação single-operator** (decisão de 2026-12-19; login enxuto em
  2026-12-31): sem papéis/multiusuário; produtor é atributo da apólice. Todo
  `POST` exige CSRF double-submit (cookie HttpOnly `corretor_csrf` +
  `X-CSRF-Token` ou campo `csrf_token`; HTMX envia pelo meta `csrf-token` no
  `app.js`) além da checagem de `Origin`.
- **Login do operador** (`AUTH_ENABLED`, desligado por padrão): credencial
  única com senha em hash **scrypt** (`AUTH_PASSWORD_HASH`) e segredo de
  assinatura de sessão (`AUTH_SESSION_SECRET`), resolvidos de `env` ou do
  `keyring` (`AUTH_CREDENTIAL_SOURCE=env|keyring`); nunca senha em texto em
  `.env`/código/log. Sessão em cookie assinado (HMAC-SHA256)
  `HttpOnly`/`SameSite=Lax`/`Secure` em HTTPS, com TTL
  (`AUTH_SESSION_TTL_MINUTES`) e invalidação automática ao trocar a senha.
  Rate limit em memória por cliente (`AUTH_LOGIN_MAX_ATTEMPTS`,
  `AUTH_LOGIN_LOCKOUT_SECONDS`; resposta 429 + `Retry-After`). Todas as rotas
  ficam protegidas quando ativo, exceto `/health`, `/healthz`, `/login`,
  `/static/*` e `/favicon.ico`; HTMX sem sessão recebe `HX-Redirect: /login`.
  `PANEL_LOCAL_ONLY=false` exige `AUTH_ENABLED=true` (validado em `Settings` e
  no `create_app`). Segredos só via env/cofre; nunca logar senha/token.
- A raiz do repositório Git é `/home/gustavo` (a home inteira). **Nunca** rodar
  `git add .` ou `git add -A` a partir da home. Adicionar caminhos explícitos:
  `git add rpas/corretor/...`.
- LGPD: nomes, CPF e dados de apólice são dados pessoais. Fixtures e seeds
  devem ser **fictícios e anonimizados**; mascarar CPF no painel; definir
  retenção de evidências (padrão: 90 dias). O domínio não persiste CPF hoje;
  quando um campo CPF chegar à UI, use o filtro Jinja `mask_cpf`
  (`123.***.***-01`) e nunca renderize o valor cru. Retenção do banco:
  eventos/execuções além de `DATA_RETENTION_DAYS` (padrão 365) e pendências
  fechadas inativas além de `CLOSED_PENDENCY_RETENTION_DAYS` (padrão 730) são
  expurgados no startup/coleta diária/`purge-evidence` e por `purge-data`.
- Auditoria: `pendency_events` guarda `actor`, `changes` (JSON de diff), nota
  e status; `collection_runs` guarda `origin` (`cli`/`web`/`scheduler`/
  `system`). O ator padrão vem de `OPERATOR_NAME`. Nunca logar payload bruto.
- Logs estruturados (`corretor.infrastructure.logging`): `LOG_FORMAT=json` por
  padrão com `request_id` (contextvar/middleware HTTP, header `X-Request-ID`),
  método/path/status/duração; `LOG_FORMAT=text` para leitura humana. Formatter
  não inclui extras arbitrários (evita vazar segredos). Subprocessos de
  renovação usam `build_subprocess_env` com allowlist de ambiente; só passam
  credenciais do portal quando `auto` e `*_CREDENTIAL_SOURCE=env`.
- Não contornar autenticação. Se o portal exigir MFA/captcha, a execução vira
  `AGUARDANDO_INTERVENCAO` e um humano conclui o login.
- A coleta é **read-only**. Nenhum adapter pode clicar em pagar/emitir.
- O painel é **local-only por padrão** (`PANEL_LOCAL_ONLY=true`): fora do
  loopback, todas as rotas recebem 403, exceto `/health`/`/healthz`. Não
  desligue isso sem `AUTH_ENABLED=true`; para acesso remoto use VPN/SSH com
  autenticação ou **login do operador + host específico** em
  `PANEL_ALLOWED_HOSTS` (ex.: ngrok com HTTPS e uvicorn `--proxy-headers` com
  `--forwarded-allow-ips=127.0.0.1`). Túnel público (ngrok etc.) sem auth é
  proibido.
- O header `Host` é validado contra `PANEL_ALLOWED_HOSTS` (padrão
  `localhost,127.0.0.1,[::1]`); hosts desconhecidos recebem 403 (proteção
  contra DNS rebinding), mesmo em `/health`.
- Arquivos sensíveis locais (`.env`, `data/`, banco, evidências, sessões,
  screenshots, resultados de renovação) devem ficar `600`/`700`. O app e os
  scripts aplicam `umask 077` e gravam com modo privado; o startup avisa se
  encontrar permissões abertas. `.env` não aceita chaves desconhecidas
  (`extra="forbid"`): remova chaves legadas antes de subir.
- Evidências, capturas de `data/discovery` e screenshots são expurgadas no
  startup e após cada coleta, além do job diário/CLI; screenshots seguem
  `SCREENSHOT_RETENTION_DAYS` (padrão 7) e o restante
  `EVIDENCE_RETENTION_DAYS` (padrão 90). Screenshots de falha do login não
  são capturados depois de credenciais digitadas.
- Erros persistidos/exibidos passam por redação de URLs
  (`redact_url`/`redact_urls` em `application/logic/redaction.py`): valores de
  query sensíveis (`token`, `session`, `code`, `auth`, senha etc.) viram
  `<redacted>`. A CSP não usa `'unsafe-inline'` nem domínios externos; scripts
  e estilos ficam em `static/`.
- Respostas dinâmicas enviam `X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`, `Permissions-Policy`, CSP e `Cache-Control: no-store` para
  HTML/CSV.

## 4. Stack

- **Python 3.12** (o `python3` do sistema é 3.8; usar `uv` com 3.12).
- **FastAPI** + **Jinja2** + **HTMX** (vendorizado em `app/static/htmx.min.js`,
  sem CDN em produção).
- **SQLAlchemy 2.0** (estilo `Mapped`) + **SQLite** em dev / **PostgreSQL** em
  produção.
- **Pydantic v2** + **pydantic-settings** para configuração.
- **PyYAML** para manifests e receitas declarativas de plugins.
- **APScheduler** para coleta diária (MVP); Celery/Redis só se houver escala.
- **pytest** + **httpx** (TestClient) para testes.
- **Playwright** como dependência opcional (extra `rpa`), apenas nos adapters
  que realmente precisarem de navegador.
- **ruff** para lint/format.

## 5. Arquitetura — Clean Architecture

Dependências apontam **sempre para dentro**. O centro é o domínio; detalhes
(FastAPI, SQLAlchemy, Playwright, arquivos) ficam nas bordas.

```
src/corretor/
  domain/                 # entidades, enums, erros e portas puras (sem IO)
    entities/             # uma classe por arquivo + __init__ reexportando
      adapter_fetch_result.py
      adapter_manifest.py
      fetch_window.py
      plugin_context.py
      raw_installment.py
      insurer.py
      policy.py
      installment.py
      pendency.py
      pendency_event.py
      collection_run.py
    enums/
      workflow_status.py
      run_status.py
    errors/               # uma exceção por arquivo
    ports/
      insurer_adapter.py
      clock.py
  application/            # casos de uso e regras de aplicação
    dto/                  # um DTO por arquivo
    ports/                # Store, AdapterProvider, EvidenceStore etc.
    logic/                # funções puras: normalization.py, diff.py, plugin_onboarding.py
    services/             # CollectionService, PendencyService
  infrastructure/         # implementações concretas
    config/settings.py
    clock/system_clock.py
    persistence/
      database.py
      store.py            # SqlAlchemyStore
      models/             # um model ORM por arquivo
        base.py
        insurer.py
        policy.py
        installment.py
        pendency.py
        pendency_event.py
        collection_run.py
    evidence/file_evidence_store.py
    plugins/
      registry.py
      loaded_plugin.py
      plugin_load_error.py
      onboarding.py       # inspeção de prontidão e scaffold a partir de _template
    portal_worker.py      # contrato comum dos workers de sessão em tools/
    container.py          # composition root (wiring manual)
  interfaces/             # entrada/saída
    web/
      app.py
      dependencies.py
      filters.py
      routes/             # um módulo de rotas por domínio
      templates/
      static/
    cli.py
  plugins/                # adapters plug-and-play (não são camada de negócio)
    demo/
      manifest.yaml
      plugin.py
      adapter.py
    bradesco/
      manifest.yaml
      plugin.py
      adapter.py          # Consulta Expressa + sessão
      consulta_expressa.py # parser consolidado de Prestações Pendentes
      mapping.py
      api_adapter.py      # API oficial OAuth2/JWT
      api_mapping.py
      proposals.py
    allianz/
      manifest.yaml
      plugin.py
      adapter.py          # tela legada + CSV do GerarArquivoServlet
      csv_export.py       # parser do CSV de Parcelas Inadimplentes
    _template/            # modelo para nova seguradora; ignorado pelo loader
  main.py                 # app = create_app()
tests/
  application/
  interfaces/
  plugins/
docs/
  PRD.md
  PLANO.md
  adapters/bradesco.md
  adapters/bradesco-api.md
  adapters/bradesco-consulta-expressa.md
  adapters/allianz.md
```

### Regra de dependência (não violar)

- `domain` **não importa** nada de `application`, `infrastructure` ou
  `interfaces`. Sem SQLAlchemy, FastAPI, requests ou Playwright.
- `application` importa apenas `domain` e suas próprias portas.
- `infrastructure` implementa as portas de `application`/`domain`; pode usar
  SQLAlchemy, filesystem, HTTP e bibliotecas de automação.
- `interfaces` importa `application` e, na composição, `infrastructure`.
- `plugins` implementam `domain.ports.InsurerAdapter` e **não importam**
  `infrastructure` nem `interfaces`.
- `container.py` é o único lugar que conhece todas as implementações concretas.
- Regra de negócio não mora em rota, template, model ORM ou plugin.

### Convenção de arquivos (obrigatória)

- **Uma classe por arquivo.** Exceções: funções puras, constantes e tipos
  auxiliares podem compartilhar o arquivo da classe a que pertencem.
- Arquivos do mesmo domínio ficam na mesma pasta: `entities/`, `enums/`,
  `errors/`, `ports/`, `dto/`, `services/`, `models/`, `routes/`.
- Cada pasta tem `__init__.py` que **reexporta** os nomes públicos, para que os
  imports externos fiquem curtos (`from corretor.domain.entities import ...`).
- Rotas são funções agrupadas por domínio (`routes/dashboard.py`,
  `routes/pendencies.py`); não criar classe de rota.
- Nome de arquivo em `snake_case`; classe em `PascalCase`; protocolos e DTOs
  também em `PascalCase`.
- Um arquivo novo de model ORM deve ser importado em
  `persistence/models/__init__.py` para registrar no metadata.
- Não criar “utils.py” genérico: a função deve morar no domínio mais próximo.

### Fluxo de coleta

```
Scheduler/CLI/Web → CollectInsurer (application)
    → AdapterProvider.get(slug) → InsurerAdapter.fetch_pending()
    → normalize → diff (puro) → Store.apply_diff (transação)
    → CollectionRun (SUCCESS/FAILED/PARTIAL) + evidência
    → painel/consultas
```

### Contrato de adapter

```python
@dataclass(frozen=True)
class RawInstallment:
    policy_number: str
    insured_name: str
    branch: str
    installment_number: int
    due_date: date
    amount_cents: int
    producer: str = ""
    boleto_url: str = ""


class InsurerAdapter(Protocol):
    manifest: AdapterManifest

    def fetch_pending(self) -> list[RawInstallment]: ...
```

Regras do contrato:

- `fetch_pending()` retorna um **snapshot completo** das pendências. Parse
  parcial deve levantar `AdapterError`, nunca retornar lista incompleta.
- O adapter não grava no banco nem conhece templates/HTTP.
- Credenciais vêm de configuração/segredo, nunca hardcoded.
- Erros de autenticação, layout ou dados devem ser explícitos.

## 6. Plataforma plug-and-play (requisito do contratante)

Adicionar uma seguradora **não pode exigir mudança no núcleo**. O núcleo
descobre plugins; o plugin entrega o adapter.

### Estrutura de um plugin

```
src/corretor/plugins/<slug>/
  manifest.yaml     # metadados
  plugin.py         # create_adapter(manifest) -> InsurerAdapter
  adapter.py        # implementação (opcional; pode ficar em plugin.py)
  recipe.yaml       # seletores/fallbacks (quando o modo for "recipe")
```

`manifest.yaml`:

```yaml
slug: demo
name: Seguradora Demo
version: 0.1.0
description: Adapter fictício para desenvolvimento
mode: python        # python | recipe
status: ready       # ready | discovery | disabled
capabilities:
  - read_only
requires_session: false
# Para portais com login, declarar também:
# session:
#   state_path: data/sessions/<slug>.json
#   login_url: https://...
#   renewal_script: renew_<slug>.py
#   auto_login_script: auto_login_<slug>.py
#   worker_markers: [auto_login_<slug>.py, renew_<slug>.py]
#   credential_provider: generic   # bradesco | allianz | generic
#   credential_two_step: false
#   credential_source: keyring    # keyring | env
#   credential_env_keys: [<SLUG>_LOGIN, <SLUG>_PASSWORD]
#   keyring_service: corretor-rpa
#   keyring_username: <slug>-login
#   auto_login_enabled: false
#   auto_login_timeout_s: 120
#   auto_login_manual_fallback_s: 0
#   auto_login_cooldown_s: 300
#   manual_command: ...
#   manual_hint: ...
# config:
#   <slug>_timeout_ms: 60000
# secret_config: [<slug>_password]
```

`plugin.py`:

```python
from corretor.domain.entities import AdapterManifest, PluginContext
from .adapter import DemoAdapter


def create_adapter(manifest: AdapterManifest, context: PluginContext) -> DemoAdapter:
    return DemoAdapter(manifest)
```

### Regras do loader

- Varre `src/corretor/plugins/` e os caminhos de `PLUGIN_PATHS`
  (`:`-separados), ignorando diretórios que começam com `_`.
- Valida `manifest.yaml`, unicidade de `slug` e o contrato `create_adapter`.
- Plugin quebrado **não derruba a plataforma**: entra em `errors` e aparece em
  `/plugins` com status de erro.
- `status: discovery|disabled` não é coletado automaticamente; `discovery`
  pode ser coletado manualmente por slug com aviso, `disabled` é bloqueado.
- Novo plugin não pode alterar `domain`, `application` ou `infrastructure`.
- Contrato coberto por teste em `tests/plugins/`; todo plugin deve passá-lo.
- Onboarding guiado: `corretor plugin new <slug> --name "..." [--session]`
  cria o plugin a partir de `_template` (o destino padrão é o primeiro
  `PLUGIN_PATHS` ou o diretório embutido; `--dir` escolhe outro) e
  `corretor plugin check [slug|--path <dir>]` valida prontidão — manifesto,
  contrato `create_adapter`/`fetch_pending`, capability `read_only`, imports
  proibidos (`corretor.infrastructure`/`corretor.interfaces`), sessão
  declarada, scripts em `embedded_tools`/`tools`, credenciais e segredos sem
  valor padrão. A lógica pura mora em
  `application/logic/plugin_onboarding.py`; a leitura de disco/AST e o
  scaffold ficam em `infrastructure/plugins/onboarding.py`. `/plugins` exibe o
  mesmo checklist por cartão (badge de prontidão) e a seção “Adicionar
  seguradora”.
- Sessão/renovação é declarativa no `manifest.yaml`: o núcleo cria os
  gerenciadores de renovação de forma genérica (`session_factory.py`), expõe
  caminho de estado/comando/dica em `/sessions` e `/plugins` sem hardcode de
  slug. Overrides de ambiente: variáveis `SLUG_STATE_PATH`, `SLUG_LOGIN_URL`,
  `SLUG_AUTO_LOGIN_ENABLED` etc. ou chaves extras no `.env`/Settings.
  Credenciais usam `credential_provider` (`bradesco`, `allianz` ou `generic`
  para keyring/env via `credential_env_keys`); o CLI `corretor credentials
  <ação> <slug>` descobre o portal pelo manifest.
- Configuração de adapter também é declarativa: cada manifest pode declarar
  `config:` (defaults tipados) e `secret_config:` (chaves viram `SecretStr` no
  `PluginContext`). `Settings` contém só opções do núcleo e rejeita chaves
  desconhecidas que não estejam declaradas nos manifests dos plugins.
- Receita declarativa (`mode: recipe`): o loader cria o `RecipeAdapter`
  genérico a partir de `recipe.yaml` (sem `plugin.py`), com seletores de
  fallback, mapeamento de colunas por cabeçalho, extração por `records`/`table`,
  validação de schema/negócio e falha explícita em layout inválido. Formato e
  operação em `docs/RECEITAS.md`; exemplo testado contra fixture em
  `tests/plugins/fixtures/recipes/recipe_porto/`.

### Resiliência a mudança de HTML

Prioridade de coleta, nesta ordem:

1. API/integração oficial;
2. endpoints internos (XHR/JSON) capturados no portal;
3. DOM com seletores semânticos;
4. fallback com LLM (fase futura, nunca caminho principal).

Regras obrigatórias:

- **Proibido** seletor posicional/frágil (`nth-child`, XPath absoluto, classes
  geradas como `_ngcontent-*`). Preferir `data-testid`, `name`, `aria-label`,
  `role`, label/texto visível e âncoras semânticas.
- Cada campo tem **lista de seletores com fallback** na receita declarativa
  versionada por seguradora, não espalhada no código.
- Colunas de tabela são mapeadas por **texto do cabeçalho**, nunca por índice.
- Todo resultado passa por validação de schema e de negócio (data, valor,
  formato de apólice, quantidade plausível).
- **Fail loud:** `SUCCESS`, `FAILED` ou `PARTIAL` por execução. “Zero
  pendências” só é válido se a coleta terminou 100%. Falha nunca vira lista
  vazia.
- Toda execução guarda evidência: JSON bruto + screenshot/trace em caso de erro.
- Watchdog: seguradora sem coleta bem-sucedida há mais de `STALE_AFTER_HOURS`
  (padrão 26h) gera alerta operacional.
- Auto-reparo só **sugere** nova receita; mudança em produção exige aprovação
  humana (dado financeiro).
- Testes de mutação de HTML (classes, ordem de colunas, wrappers, labels) são
  parte da definição de pronto da camada de extração.
- LLM, quando existir: recebe apenas o recorte necessário, com PII mascarada,
  saída estruturada e validação obrigatória; confiança baixa = `PARTIAL`.

## 7. Modelo de dados (MVP)

| Tabela | Campos principais |
|---|---|
| `insurers` | `id`, `slug` UNIQUE, `name`, `adapter`, `active`, `last_run_at`, `last_success_at` |
| `collection_runs` | `id`, `insurer_id`, `status`, `started_at`, `finished_at`, `items_found`, `new_count`, `resolved_count`, `error`, `evidence_path`, `origin` |
| `policies` | `id`, `insurer_id`, `kind`, `policy_number`, `insured_name`, `branch`, `producer`; UNIQUE (`insurer_id`, `kind`, `policy_number`) |
| `installments` | `id`, `policy_id`, `number`, `due_date`, `amount_cents`, `boleto_url`, `boleto_code`, `external_id`, `alerts`, `payment_method`, `adjusted_vigency`, `insurer_status`, `is_active`, `first_seen_at`, `last_seen_at`; UNIQUE (`policy_id`, `number`, `due_date`) |
| `pendencies` | `id`, `installment_id` UNIQUE, `workflow_status`, `action`, `action_date`, `new_due_date`, `deadline`, `assigned_to`, `notes`, timestamps |
| `pendency_events` | `id`, `pendency_id`, `from_status`, `to_status`, `note`, `actor`, `changes` (diff JSON), `created_at` (auditoria) |

Convenções:

- dinheiro em **centavos** (`amount_cents`, inteiro); nunca float;
- datas de vencimento em `date` (ISO); timestamps em **UTC** (naive no SQLite);
- exibição no fuso `America/Sao_Paulo`;
- sem soft delete; presença no snapshot é controlada por `installments.is_active`.

### Tipos de pendência (`kind`)

- `PARCELA`: parcela de apólice já emitida (ex.: “Parcelas em Atraso”).
- `PROPOSTA`: proposta pendente / 1ª parcela (CCB) aguardando emissão
  (ex.: “Propostas Pendentes”).
- A chave de deduplicação inclui o tipo: (`kind`, `policy_number`,
  `installment_number`, `due_date`). Uma proposta e uma apólice com o mesmo
  número não colidem.
- O painel deve exibir o tipo e permitir filtrar por ele.
- O status exibido na visão planilha é derivado: abertos → `PENDENTE`;
  regularizada → `REGULARIZADA`; vencida → `VENCIDA`; descartada → `DESCARTADA`.
- A **visão planilha** (`/planilha`) e o `export-planilha.csv` devem manter as
  colunas operacionais: DATA AÇÃO, CIA, TIPO, SEGURADO, RAMO, FORMA PAGTO,
  VENCIMENTO, PARCELA PENDENTE, VIGENCIA AJUSTADA, AÇÃO, PRODUTOR, NOVO VENC,
  DATA LIMITE, STATUS.

### Status do workflow

```
DETECTADA → EM_ANALISE → AVISADA → REGULARIZADA
                                  ├→ VENCIDA
                                  └→ DESCARTADA
```

- Abertos: `DETECTADA`, `EM_ANALISE`, `AVISADA`.
- Fechados: `REGULARIZADA`, `VENCIDA`, `DESCARTADA` (VENCIDA ainda exige ação,
  mas sai da fila de “a vencer”).
- Se uma parcela regularizada reaparece no snapshot, reabre como `DETECTADA`
  com evento.
- `DESCARTADA` é decisão manual e **não** reabre automaticamente; se
  reaparecer, registrar evento e sinalizar para humano.
- `VENCIDA` é aplicada por rotina diária quando `due_date < hoje` e o status
  está aberto; a UI também calcula o atraso para exibição.

### Regras de diff

- Chave de deduplicação: (`insurer`, `kind`, `policy_number`,
  `installment_number`, `due_date`).
- Execução bem-sucedida: parcelas ativas ausentes do snapshot viram
  `is_active=False` e a pendência aberta vira `REGULARIZADA` automaticamente,
  com evento “não consta na coleta de <data>”.
- Execução falha: **nada** é marcado como resolvido; status anterior é mantido
  e o painel indica dados desatualizados.
- Execução `PARTIAL`: apenas os tipos em `completed_kinds` podem ser
  regularizados por ausência; fonte com erro ou desligada não apaga pendências
  que não foram verificadas.
- Janela por fonte: `completed_windows` limita a regularização por ausência ao
  período efetivamente consultado. A Consulta Expressa do Bradesco cobre 90
  dias; parcela com vencimento fora da janela é preservada mesmo ausente.
- Anomalia de snapshot: se, por tipo concluído, a base ativa elegível é ≥
  `SNAPSHOT_ANOMALY_MIN_ITEMS` (padrão 4) e o snapshot recebido cai abaixo de
  `SNAPSHOT_ANOMALY_DROP_RATIO` (padrão 0.5), a execução vira `PARTIAL`,
  bloqueia a regularização automática daquele tipo e registra o detalhe no
  erro e na evidência (`snapshot_anomalies`). Nunca zerar pendências em massa
  por suspeita de bug de adapter.
- Reexecutar no mesmo dia deve ser idempotente (sem duplicar parcela, pendência
  ou evento).

## 8. Interface (Jinja + HTMX)

- Rótulos em **português**; código e nomes de domínio em inglês.
- `base.html` + partials: `dashboard_content`, `summary`, `table`, `row`,
  `runs_table`.
- Filtros (seguradora, status, busca) ficam **fora** do bloco trocado pelo
  HTMX, para não perder foco durante a digitação.
- Ações HTMX que apontam para `#dashboard-content` usam
  `hx-swap="innerHTML"`; o partial não inclui o wrapper. `outerHTML` remove o
  alvo e quebra o próximo filtro/ação. Regressão em
  `tests/interfaces/test_dashboard_templates.py`.
- Semântica dos filtros: **“Vencidas e atrasadas”** (`VENCIDAS`, e o card
  “Vencidas”) = abertas ou em status `VENCIDA` com vencimento anterior a hoje;
  **“Vencida”** = status de workflow; **“Precisa de ação”** = abertas +
  `VENCIDA`. Não confundir os dois últimos.
- Os cards de resumo (`summary.html`) refletem os filtros de **seguradora,
  tipo, produtor e busca**; o filtro de **status** altera apenas a tabela (os
  cards continuam sendo o recorte de pendências abertas). O card “Seguradoras
  com pendência · de N” acompanha o filtro de seguradora. Coberto por
  `tests/interfaces/test_dashboard_summary.py` e
  `tests/interfaces/test_management_filters.py`.
- O filtro **Produtor** (`producer`, com `__sem__` para “Sem produtor”) vale
  para painel, planilha e exportações CSV; o valor entra na query dos links de
  exportação e no `PendencyFilters` (`_scope_conditions` no store).
- **Ações em lote** no painel: `POST /pendencies/bulk-status` recebe
  `pendency_ids` (checkbox com `form="bulk-form"`), `workflow_status` e
  `change_reason`, preserva os filtros ativos via `hx-include="#filters"`,
  exige motivo para `DESCARTADA` (browser e servidor), registra ator/diff/origem
  por pendência via `PendencyService.update_status_bulk`, ignora já-no-status e
  inexistentes e devolve o partial do painel com contagem. A seleção em massa
  é operada pelo `app.js` (`syncBulkSelection`, select-all e confirmação de
  status que fecham a fila); coberto por `tests/interfaces/test_bulk_actions.py`.
- `/sessions`: **“Forçar expiração da conexão”** fica dentro de “Avançado →
  Opções de teste” (com confirmação) quando há `state.json`; o estado/path e o
  comando manual também ficam em “Avançado”. O login automático só aparece
  como ação destacada quando a conexão precisa de renovação.
- `GET /dashboard` devolve partial; `GET /` devolve a página completa.
- `POST /collect` enfileira uma coleta em background e devolve o partial com o
  status do job. O painel faz polling de `/collection/status/{job_id}` e
  atualiza `#dashboard-content` quando o job termina. O botão global inclui
  plugins `discovery` na coleta manual; o scheduler continua restrito a
  `ready`. A renovação de sessão ocorre dentro do job; se a sessão do Bradesco
  expirar, o job tenta o login automático e repete a coleta.
- A tela principal não expõe erro técnico nem mecânica de portal: mostra status
  amigável, idade dos dados e, quando necessário, uma ação de reconexão.
  Detalhes completos ficam em `/runs` e `/sessions`.
- `/relatorios` consolida aging da fila de ação (abertas + `VENCIDA`),
  valor em aberto/em atraso e totais por seguradora/produtor; filtros HTMX por
  seguradora, produtor e tipo atualizam também `#report-filter-actions` via OOB
  e o link `/export-relatorio.csv` (colunas detalhadas com dias e faixa de
  atraso). A agregação é pura em `application/logic/reports.py`.
- `/digest` (HTML) e `/digest.txt` (texto puro) consolidam o resumo
  operacional: scheduler, alertas de falha/sessão/plugin e pendências por
  seguradora; ambos usam `Cache-Control: no-store` e o texto redige URLs.
- Atualização de status na linha via `hx-post` + swap da `<tr>`, com
  `aria-label`, confirmação para status que fecham a pendência, toast com
  **Desfazer** (`hx-swap-oob` em `#toast-region`) e restauração de foco.
  A resposta dispara `HX-Trigger-After-Swap: status-changed` para o Painel
  recarregar tabela/resumo preservando filtros; `Descartada` na linha pede
  motivo (obrigatório no servidor e registrado no histórico) e o Desfazer usa
  `hx-swap="none"` para funcionar mesmo quando a linha saiu do filtro.
- Ações do Painel (`Atualizar dados`, `Atualizar vencidas`, `Tentar novamente`
  e repetição pós-reconexão) enviam `hx-include="#filters"` e preservam os
  filtros ativos nas respostas e no link de exportação.
- Polling de `/collection/status/{job_id}` para job inexistente (ex.: restart)
  devolve partial terminal 200 sem `hx-get`/`hx-trigger` para encerrar o loop;
  o runner mantém no máximo 50 jobs em memória. Pedidos de coleta concorrentes
  de escopos diferentes entram em **fila** (não são descartados); pedidos
  idênticos reaproveitam o job ativo. Cada coleta tem watchdog
  (`COLLECTION_TIMEOUT_S`, padrão 900s): ao expirar, a execução vira falha,
  a run em `RUNNING` daquela seguradora é encerrada e o worker de renovação
  ligado à coleta é terminado. O job diário passa pelo mesmo runner.
- O painel mostra, no topo do conteúdo, um aviso quando há pendências
  `VENCIDA` fora da fila padrão de abertas (“N pendências vencidas precisam de
  ação”, com link para `?status=ACAO`) e quando a coleta automática está
  inativa (scheduler desligado ou nenhum plugin `ready`). `/plugins` tem uma
  seção **“Coleta automática”** com estado do scheduler, próxima execução e
  plugins prontos/em homologação.
- `/runs` ignora status/período inválidos e faz fallback de `page` não inteiro
  para 1; `/plugins` calcula órfãos usando todos os manifests (demo oculto em
  produção não vira falso aviso “sem integração”).
- Página de detalhe da pendência: campos preenchidos primeiro, campos vazios
  em “Ver campos vazios”, `ID externo` em “Detalhes técnicos”, ajuda de status
  e **“Motivo da alteração”** obrigatório ao escolher `Descartada` (validado no
  browser e no servidor, registrado no histórico). O histórico mostra ator e
  diff dos campos; `/runs` mostra a origem da coleta (`Painel`, `Agendador`,
  `Manual (CLI)`). Aviso de alterações não
  salvas (`beforeunload` + indicador) e barra de salvar fixa no mobile.
  Erro de validação aparece inline (HTTP 400) preservando os valores digitados.
- Planilha em largura total (`container-wide`) e densidade compacta, com
  cabeçalho, primeira coluna (“Data ação”) e coluna “Abrir” fixos na rolagem
  horizontal.
- Coletas (`/runs`): filtros por seguradora, status e período via HTMX (ações
  sincronizadas por OOB), paginação de 20 por página preservando filtros,
  coluna de duração e detalhe do erro expansível; tabela em cards no mobile.
- Exportação CSV com os filtros atuais. Filtros do Painel e da Planilha usam
  HTMX e atualizam também as ações (`#filter-actions` /
  `#planilha-filter-actions` via OOB), inclusive “Limpar filtros” e o link de
  exportação; busca vazia mostra “Nenhum resultado para estes filtros” e o
  aviso de seguradora em atenção separado.
- Página `/plugins` (Seguradoras) usa rótulos operacionais (“Em homologação”,
  “Disponível”, “Demonstração”), mostra saúde, prontidão para produção
  (bloqueios/avisos via `plugin check`, com dica de correção) e ação principal,
  esconde versão/capabilities/caminho do state em “Detalhes técnicos” e traz a
  seção “Adicionar seguradora” com o fluxo guiado (`plugin new` → implementar
  → `plugin check` → promover a `ready`). O plugin demo
  só aparece em `development`. Permite **coletar agora** por seguradora,
  inclusive `discovery`; a ação roda em background, tenta renovar a sessão
  automaticamente e repete a coleta.
- Erros 404 em navegação HTML exibem `404.html` com link para o painel; API e
  requests sem `Accept: text/html` continuam recebendo JSON.
- Mobile (≤620px): tabelas de pendências e coletas viram cards com labels,
  cards de resumo em 2×2, alvos de toque ≥44px e tabela da Planilha mantém
  rolagem horizontal com barra visível e aviso.
- `GET /health` e `GET /healthz` expõem o mesmo status JSON (banco,
  seguradoras desatualizadas/falhas e erros de plugin), além de `warnings`,
  `scheduler` (habilitado/executando/próxima execução/agenda), `collection`
  (job em andamento, idade, fila, timeout), `renewals_running` e `plugins`
  (prontos/em homologação/desativados). Responde `503` com `status:
  "unavailable"` quando o banco está indisponível e `503` com `status:
  "degraded"` quando há seguradora em `FAILED`/`PARTIAL`/`NEEDS_ATTENTION`/
  `STALE` ou erro de plugin; `200`/`ok` no caso saudável (seguradora apenas
  `NEVER_COLLECTED` gera aviso, não 503). `/health` existe para sondas de
  infraestrutura.
- Renovações rodam workers em grupo de processos próprio (Chrome/Xvfb morrem
  junto com o worker); timeout, expiração por idade máxima, `force_expire`,
  shutdown do painel e recuperação no startup encerram o grupo (`killpg`).
  Para PIDs lidos de arquivo após restart, só mata se o cmdline corresponder
  ao script de renovação, evitando matar processo que herdou o PID.
- Página `/sessions` lista o status da sessão por portal e permite renovar:
  o botão abre o navegador, espera o login manual, salva o `state.json`
  automaticamente e faz polling do resultado. Também permite **forçar a
  expiração** removendo o `state.json` local e o resultado da renovação para
  testar o fluxo. Falha de conexão no `POST
  /collect` não bloqueia a resposta: o job roda em background, o painel mostra
  o progresso e faz polling do status; ao restabelecer a conexão, a coleta é
  repetida. Se a renovação falhar, o painel mostra uma ação amigável de
  reconexão e mantém o detalhe completo em `/sessions`/`/runs`.
  O endpoint de renovação abre um navegador na máquina do servidor. As rotas de
  conexão exigem **loopback** por padrão (`SESSION_RENEWAL_LOCAL_ONLY=true`) e
  retornam `403` fora dele; o `POST /collect` também pode iniciar renovação. O
  gate vale para `POST /collect`, `POST /collect/{slug}` e
  `POST /plugins/{slug}/collect` quando `auto_renew=true`. Atrás de proxy
  reverso no mesmo host, use uvicorn com `--proxy-headers` e
  `--forwarded-allow-ips` restrito ao proxy (ver `docs/DEPLOY.md`). `POST` de
  mudança de estado com `Origin` de outro site é rejeitado (403); CSRF
  double-submit vale em todos os `POST`, inclusive `/login` e `/logout`.
  Quando `AUTH_ENABLED=true`, todas as rotas exigem sessão de operador exceto
  `/health`, `/healthz`, `/login`, `/static/*` e `/favicon.ico`; a página
  `/login` mostra o formulário e o topo exibe **Sair** quando autenticado.
- O painel tem a seção **“Atualizações pendentes”** com estado por seguradora
  (não atualizada, atualização parcial, reconexão pendente, dados
  desatualizados, sem atualização), resumo amigável e ação por seguradora
  (`Tentar novamente`, `Coletar agora`, `Reconectar`). As pills de seguradora
  são clicáveis e filtram o painel; a fila abre por padrão com **pendências
  abertas**. `/sessions` e `/runs` (Coletas) mantêm o detalhe completo do erro;
  a tela principal não exibe stack trace nem nome de portal.
- Acessibilidade básica: labels associados, foco visível, contraste, tabela
  semântica.
- Login (`/login`, `POST /logout`): página própria sem navegação lateral,
  usuário/senha com labels associados e `autocomplete`, erro inline
  (`role="alert"`), CSRF no formulário; com `AUTH_ENABLED=true` o topo mostra o
  usuário e **Sair**. Sem inline JS/CSS.
- Sem framework de frontend/build step. CSS próprio e enxuto.

## 9. Comandos (após o scaffold)

```bash
uv venv --python 3.12
uv pip install -e ".[dev,rpa]"
cp .env.example .env

uv run python -m corretor.cli init-db   # aplica migrações Alembic
uv run python -m corretor.cli seed          # demo + dados fictícios
uv run python -m corretor.cli collect all   # coleta manual
uv run python -m corretor.cli collect bradesco  # exige sessão salva
uv run python -m corretor.cli purge-evidence  # aplica a retenção configurada
uv run python -m corretor.cli purge-data    # aplica só a retenção do banco
uv run python -m corretor.cli backup        # copia o SQLite (opcional: destino)
uv run python -m corretor.cli plugins       # lista plugins e erros
uv run python -m corretor.cli auth generate-env   # imprime AUTH_USERNAME/HASH/SESSION_SECRET para o .env
uv run python -m corretor.cli auth set-password   # grava hash+segredo no keyring (AUTH_CREDENTIAL_SOURCE=keyring)
uv run python -m corretor.cli auth status         # confere se o login do operador está configurado
uv run python -m corretor.cli plugin new porto --name "Porto Seguro" --session  # cria plugin a partir do modelo
uv run python -m corretor.cli plugin check porto   # valida prontidão (ou 'all' / --path)
uv build                                    # wheel inclui migrations/templates/static/tools embutidos
uv run uvicorn corretor.main:app --reload   # apenas desenvolvimento

uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Em produção/operação contínua, **não use `--reload`** nem terminal aberto:
instale o unit de usuário em `deploy/corretor-panel.service` (ver
`docs/DEPLOY.md`). Processo iniciado no terminal morre ao fechar o terminal e o
reload derruba jobs/renovações em memória.

Bradesco: a fonte principal é a **Consulta Expressa → Prestações Pendentes**
(consolidada, janela de 90 dias). Gere a sessão com login manual (nunca salve a
senha), copie o `state.json` para `data/sessions/bradesco.json` e rode
`uv run python -m corretor.cli collect bradesco`. Para validar o fluxo HTML,
use `BRADESCO_MODE=html`; o modo `auto` pode escolher a API oficial se as
credenciais estiverem preenchidas. A Consulta Expressa legada exige navegador
**visível** (`BRADESCO_HEADLESS=false`); em servidor, usar Xvfb/noVNC. O plugin
está com `status: ready` desde 2026-12-19. A coleta automática considera apenas
plugins `ready`; `discovery` e `disabled` ficam fora. Com Parcelas e Propostas
habilitadas, uma falha em uma fonte gera `PARTIAL` e não regulariza o tipo que
não foi verificado; a ausência só regulariza dentro da janela de 90 dias.

Configuração por ambiente (`.env`): `ENVIRONMENT` (padrão `production`),
`PANEL_LOCAL_ONLY`, `PANEL_ALLOWED_HOSTS`, `AUTH_ENABLED` (padrão `false`),
`AUTH_USERNAME`, `AUTH_CREDENTIAL_SOURCE` (`env|keyring`),
`AUTH_PASSWORD_HASH`, `AUTH_SESSION_SECRET`, `AUTH_KEYRING_SERVICE`,
`AUTH_KEYRING_USERNAME`, `AUTH_SESSION_TTL_MINUTES` (padrão 480),
`AUTH_LOGIN_MAX_ATTEMPTS` (padrão 5), `AUTH_LOGIN_LOCKOUT_SECONDS`
(padrão 300), `DATABASE_URL`,
`EVIDENCE_DIR`, `DISCOVERY_DIR`, `EVIDENCE_RETENTION_DAYS`,
`SCREENSHOT_RETENTION_DAYS`, `ENABLE_SCHEDULER`, `SCHEDULER_HOUR`,
`SCHEDULER_MINUTE`, `SCHEDULER_DAYS`, `TIMEZONE`, `STALE_AFTER_HOURS`,
`PLUGIN_PATHS`, `SEED_DEMO`, `BACKGROUND_COLLECTION_ENABLED`,
`COLLECTION_TIMEOUT_S`, `SNAPSHOT_ANOMALY_MIN_ITEMS` (padrão 4),
`SNAPSHOT_ANOMALY_DROP_RATIO` (padrão 0.5), `DATA_RETENTION_DAYS` (padrão 365),
`CLOSED_PENDENCY_RETENTION_DAYS` (padrão 730), `OPERATOR_NAME`,
`BACKUP_DIR`, `BACKUP_RETENTION_DAYS` (padrão 30), `LOG_LEVEL`,
`LOG_FORMAT` (`json`|`text`), `BRADESCO_STATE_PATH`,
`BRADESCO_ENDPOINT`, `BRADESCO_PROPOSALS_ENDPOINT`,
`BRADESCO_CONSULTA_EXPRESSA_URL`, `BRADESCO_COLLECT_PARCELAS`,
`BRADESCO_COLLECT_PROPOSALS`, `BRADESCO_PRESTACOES_DAYS`,
`BRADESCO_PRESTACOES_MAX_PAGES`, `BRADESCO_HEADLESS`,
`BRADESCO_TIMEOUT_MS`, `ALLIANZ_STATE_PATH`, `ALLIANZ_LEGACY_URL`,
`ALLIANZ_EXPORT_URL`, `ALLIANZ_HEADLESS`, `ALLIANZ_TIMEOUT_MS`,
`ALLIANZ_MAX_PAGES`, `ALLIANZ_LOGIN_URL`, `ALLIANZ_CREDENTIAL_SOURCE`
(`keyring|env`), `ALLIANZ_KEYRING_SERVICE`, `ALLIANZ_KEYRING_USERNAME`,
`ALLIANZ_LOGIN`, `ALLIANZ_LOGIN_PASSWORD`, `ALLIANZ_AUTO_LOGIN_ENABLED`,
`ALLIANZ_AUTO_LOGIN_HEADLESS`, `ALLIANZ_AUTO_LOGIN_TIMEOUT_S`,
`ALLIANZ_AUTO_LOGIN_MANUAL_FALLBACK_S`, `ALLIANZ_AUTO_LOGIN_COOLDOWN_S`.

O schema é criado/atualizado com Alembic (`Database.migrate()`, baseline
`0001_baseline`, carimbando bancos legados sem `alembic_version`); SQLite usa
WAL, `busy_timeout` e `foreign_keys=ON`. O job diário gera backup em
`BACKUP_DIR`; restore está em `docs/DEPLOY.md`. Não recrie tabelas com
`create_all` em produção.

API Bradesco: `BRADESCO_MODE` (`auto|api|html`), `BRADESCO_API_BASE_URL`,
`BRADESCO_API_TOKEN_URL`, `BRADESCO_API_CLIENT_ID`,
`BRADESCO_API_CLIENT_SECRET`, `BRADESCO_API_SECRET_SOURCE` (`env|keyring`),
`BRADESCO_API_KEYRING_SERVICE`, `BRADESCO_API_KEYRING_USERNAME`,
`BRADESCO_API_CNPJ_PROVEDOR`, `BRADESCO_API_CPF_CNPJ_CORRETOR`,
`BRADESCO_API_SCOPE`, `BRADESCO_API_FEATURE_TOGGLE`,
`BRADESCO_API_TOKEN_EXTRA`, `BRADESCO_API_CERT_PATH`,
`BRADESCO_API_KEY_PATH`, `BRADESCO_API_CA_BUNDLE`, `BRADESCO_API_VERIFY_TLS`,
`BRADESCO_API_TIMEOUT_MS`. Segredos vêm de cofre/keyring, nunca do repositório.

Renovação assistida: `BRADESCO_LOGIN_URL`, `SESSION_RENEWAL_ENABLED`,
`SESSION_RENEWAL_TIMEOUT_S`, `SESSION_RENEWAL_LOCAL_ONLY`. O botão web usa
`tools/renew_bradesco.py`; em servidor sem `DISPLAY` é necessário noVNC/agente
local. Não expor o endpoint de renovação sem autenticação. Com
`SESSION_RENEWAL_LOCAL_ONLY=true` (padrão), as rotas de conexão só aceitam
`127.0.0.1`/`::1`.

Login automático: `BRADESCO_AUTO_LOGIN_ENABLED`,
`BRADESCO_CREDENTIAL_SOURCE` (`keyring|env`), `BRADESCO_KEYRING_SERVICE`,
`BRADESCO_KEYRING_USERNAME`, `BRADESCO_LOGIN` (CNPJ da primeira página),
`BRADESCO_LOGIN_USER` (CPF da segunda página), `BRADESCO_LOGIN_PASSWORD`,
`BRADESCO_AUTO_LOGIN_HEADLESS`, `BRADESCO_AUTO_LOGIN_TIMEOUT_S`,
`BRADESCO_AUTO_LOGIN_MANUAL_FALLBACK_S`, `BRADESCO_AUTO_LOGIN_COOLDOWN_S`.
Credenciais do portal ficam no keyring/Vault
(nunca em código, `.env` commitado ou logs). O worker
`tools/auto_login_bradesco.py` normaliza CNPJ/CPF para dígitos, fecha o banner
de cookies por texto e espera a transição do CNPJ para a página de CPF/senha
(`login.bradescoseguros.com.br`) antes de decidir o próximo passo. Se houver
captcha/MFA, retorna `captcha` e a UI oferece renovação manual. Com
`BRADESCO_AUTO_LOGIN_MANUAL_FALLBACK_S>0`, o worker mantém o navegador visível
aberto para o operador concluir o login e salva o `state.json` se a área logada
aparecer; isso exige `DISPLAY` e força o modo visível. O worker falha rápido
(com URL, título e screenshot) quando o layout esperado não aparece após o
CNPJ, em vez de esperar o timeout inteiro. A coleta automática e o
`POST /collect` tentam `auto_renew()` quando o resultado é `NEEDS_ATTENTION` e
repetem a coleta em caso de sucesso — o fluxo normal não exige clique em
“Renovar”. O job de coleta roda em background e o painel faz polling do status;
a renovação e a repetição acontecem dentro do job. Um lock impede dois workers
simultâneos e o cooldown (`BRADESCO_AUTO_LOGIN_COOLDOWN_S`, padrão 300s) evita
repetir o login automático logo após uma falha; a renovação manual em
`/sessions` ignora o cooldown. Não contornar captcha/MFA nem expor o endpoint
publicamente sem autenticação.

Allianz: o login automático lê `ALLIANZ_LOGIN`/`ALLIANZ_LOGIN_PASSWORD` (env)
ou o keyring; a tela usa `input[name='username']`, `input[name='password']` e
**Iniciar sessão**. Depois do login, a entrada no legado exige o handshake de
checksum da SPA: abra **Gestão → Financeiro → Gestão de Parcelas** (nunca
`/drbl13/avencer/control.do` por deep link; sem o checksum o portal devolve
`errServlet.jsp?err=error.checksum.validation`). O worker obtém o checksum no
BFF da SPA, replica o formulário `SEAServlet` no iframe e espera
`table#tableResult`; só então publica o `state.json`. Se a tela legada não
carregar, o login é descartado e a conexão continua expirada. Com
`ALLIANZ_AUTO_LOGIN_MANUAL_FALLBACK_S>0`, mantém o navegador visível aberto
para conclusão manual; sem o fallback, falha com instrução explícita. O botão
**Renovar manualmente** em `/sessions` usa `tools/renew_allianz.py`, que não
precisa de credenciais no `.env`: o operador faz o login no navegador e abre o
menu acima; o estado é salvo quando a tela legada carregar.

## 10. Convenções de código

- Type hints em todo código público; `from __future__ import annotations`.
- Modelos SQLAlchemy 2.0 com `Mapped[...]`; sem queries em templates/rotas.
- Erros de domínio explícitos (`AdapterError`, `ValidationError`); proibido
  `except` genérico que engole falha.
- Logs estruturados; nunca `print`. Nunca logar credenciais, CPF ou payload
  bruto com PII.
- Funções pequenas e testáveis; regra de negócio em `domain/` ou `application/`,
  não em rotas, templates ou plugins.
- Comentários em português apenas quando explicarem o “porquê”; código em inglês.
- Sem `sleep` fixo em automação de navegador: esperar por condição semântica.
- Datas: usar `date`/`datetime` tipados; nunca strings soltas no domínio.
- Plugin novo não altera o núcleo; se precisar de uma porta nova, primeiro
  atualize `domain`/`application` e este documento.

## 11. Testes

- `pytest` com banco SQLite temporário; **sem rede** nos testes.
- Fixtures de HTML/JSON **anonimizadas** por seguradora.
- Cobertura mínima obrigatória:
  - coleta cria parcelas/pendências e é idempotente;
  - parcela ausente em run de sucesso é regularizada;
  - run com falha não resolve nada e registra `FAILED`;
  - dados inválidos do adapter viram erro, não registro corrompido;
  - atualização de status gera evento;
  - página inicial e partial HTMX respondem 200;
  - filtros e exportação CSV;
  - loader de plugins descobre `demo`, ignora `_template` e isola plugin quebrado;
  - CSRF rejeita POST sem token/inválido e aceita header/campo válidos;
  - com `AUTH_ENABLED=true`: rotas protegidas redirecionam para `/login`,
    `/health`/`/healthz`/estáticos seguem públicos, login inválido/rate limit,
    cookie `HttpOnly`/`SameSite=Lax`/`Secure` em HTTPS, expiração/troca de
    senha e logout invalidam a sessão;
  - auditoria registra ator/diff/origem da coleta e retenção expurga dados antigos.
- Testes de mutação de HTML entram junto com o primeiro adapter real.
- CI (`.github/workflows/ci.yml`) roda lint, pytest, build, passo explícito de
  mutação dos parsers HTML/CSV e job E2E headless com banco sintético
  (`seed_e2e_fixture.py`) — sem rede, sem dados reais e sem credenciais.
- Mudanças de UI/HTMX: rodar o E2E da skill `corretor-e2e`; para escrita,
  copiar o SQLite para `/tmp` e usar `EVIDENCE_DIR` temporário.
- Playwright usa o Chrome do sistema (`channel="chrome"`); o Chromium bundled
  pode não estar instalado.
- Nenhum teste pode depender de `links.txt` ou da seguradora real.

## 12. Definição de pronto

Uma entrega só termina quando:

- `uv run pytest -q` passa;
- `uv run ruff check .` e `uv run ruff format --check .` passam;
- caminho de erro está testado (não só o caminho feliz);
- mudança de UI/HTMX validada com E2E Playwright (skill `corretor-e2e`) quando
  aplicável;
- nenhum segredo/PII no diff;
- `docs/PRD.md`, README e AGENTS.md atualizados se escopo/arquitetura mudarem.

## 13. Roadmap

| Fase | Entrega |
|---|---|
| 0 | **Concluída:** Clean Architecture + loader de plugins + adapter demo + painel Jinja/HTMX + CLI + testes |
| 1 | **Bradesco em produção assistida:** modo sombra, promoção a `ready`, coleta em dias úteis, `PARTIAL`, retenção de evidências e proteção do `/sessions` |
| 2 | Operação diária e segurança: autenticação/papéis, watchdog com alerta, digest interno e workflow auditável |
| 3 | Cobertura e resiliência: Allianz, receita declarativa, testes de mutação e Porto |
| 4 | Infraestrutura: Alembic/Postgres/Docker, backup, métricas e deploy |
| 5 | Integração com o sistema da corretora (API/webhook idempotente) |

## 14. Perguntas em aberto

- “Parcela pendente” é parcela não paga pelo cliente ou comissão da corretora?
- Qual sistema receberá os dados (ERP/CRM) e por qual interface?
- Quantas seguradoras, apólices e usuários no escopo?
- Algum portal exige MFA, certificado ou captcha?
- Canal de alerta interno preferido (e-mail, WhatsApp, Telegram)?
- Onde hospedar (IP fixo é importante; portais podem bloquear datacenter)?
- **Decidido (06/11/2026):** uma única corretora (single-tenant), com várias seguradoras. Operação multi-corretora fica fora do escopo.
- Prazo de retenção de evidências e política de LGPD da corretora?

## 15. Não faça

- Não ler `senha` nem expor credenciais de `links.txt`.
- Não implementar adapter real sem spike de descoberta documentado.
- Não usar seletor posicional/frágil.
- Não retornar lista vazia quando a coleta falhar.
- Não adicionar pagamento/emissão de boleto.
- Não introduzir React/Vue/build step no MVP.
- Não rodar `git add .` a partir da home.
- Não rodar E2E de escrita no banco real; use uma cópia temporária do SQLite.
- Não usar `hx-swap="outerHTML"` em ações que apontam para
  `#dashboard-content`; o partial não repõe o wrapper.
- Não commitar `data/`, `.env`, banco, evidências ou imagens com dados pessoais.
- Não colocar regra de negócio em plugin, rota ou template.
- Não fazer plugin importar `infrastructure`/`interfaces`.
