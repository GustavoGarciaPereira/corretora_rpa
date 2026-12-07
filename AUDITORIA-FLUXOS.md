# Auditoria de Código e Mapa dos Fluxos Implementados

**Projeto:** Corretor RPA  
**Data da auditoria:** 04/12/2026  
**Escopo:** `src/corretor/`, `tools/` e `tests/`  
**Tipo:** auditoria de leitura, sem alteração de código  
**Restrições respeitadas:** `.env`, `senha` e `links.txt` não foram lidos.

> **Nota (2026-12-07):** este documento é o retrato da auditoria de 04/12/2026.
> O fluxo do Bradesco mudou em 06/12/2026 para a **Consulta Expressa
> consolidada** (Prestações Pendentes, janela de 90 dias); o estado atual está
> em [`docs/adapters/bradesco-consulta-expressa.md`](docs/adapters/bradesco-consulta-expressa.md).
> O `FLUXOGRAMA.svg` também é o retrato dessa data.

## Estado validado

| Verificação | Resultado |
|---|---|
| `uv run pytest -q` | 119 testes passando |
| `uv run ruff check .` | OK |
| `uv run ruff format --check .` | OK |
| Árvore Git | limpa |
| Arquivos sensíveis rastreados | nenhum |

## Diagrama do fluxo

O fluxo geral está em [`FLUXOGRAMA.svg`](FLUXOGRAMA.svg). A fonte editável é [`FLUXOGRAMA.dot`](FLUXOGRAMA.dot); a versão `FLUXOGRAMA.png` é gerada localmente para visualização rápida, mas `*.png` está no `.gitignore`.

Para regenerar:

```bash
dot -Tsvg FLUXOGRAMA.dot -o FLUXOGRAMA.svg
dot -Tpng -Gdpi=160 FLUXOGRAMA.dot -o FLUXOGRAMA.png
```

---

## 1. Leitura executiva

O projeto tem um núcleo bem definido e os fluxos principais estão implementados de ponta a ponta:

- coleta manual, agendada e via web;
- adapters plug-and-play com isolamento de plugin quebrado;
- normalização, diff idempotente e regularização por ausência;
- tratamento de `PARTIAL` por fonte;
- renovação manual e login automático do Bradesco;
- painel, filtros, workflow, planilha, CSV, histórico, saúde e conexões;
- evidências JSON com retenção;
- CLI operacional.

Os maiores riscos encontrados não são de arquitetura, e sim de visibilidade operacional e concorrência:

1. O filtro e o card **“Vencidas” zeram depois do `mark_overdue`**, embora existam pendências `VENCIDA`.
2. **`/health` pode devolver 500 em vez de 503 quando o banco cai**, porque consulta o banco mesmo após o `ping` falhar.
3. **Não há lock de coleta**: scheduler, web e CLI podem coletar a mesma seguradora ao mesmo tempo.
4. **Execução travada em `RUNNING` não é reconciliada** e não entra em “Precisa de atenção”.
5. **Plugin novo `ready` não é coletado automaticamente** enquanto não existir uma linha em `insurers`.
6. **A camada de sessão é hardcoded no Bradesco**, apesar do requisito de plug-and-play.

---

## 2. Arquitetura em uma tela

```text
┌──────────────────────────── Interfaces ────────────────────────────┐
│  FastAPI/Jinja/HTMX          CLI                  main.py          │
│  rotas web                   argparse             create_app()     │
└───────────────┬──────────────────┬──────────────────────┬──────────┘
                │                  │                      │
                ▼                  ▼                      ▼
┌──────────────────────────── Application ──────────────────────────┐
│ CollectionService        PendencyService        DTOs               │
│ normalize_items()        compute_diff()                            │
└───────────────┬──────────────────┬──────────────────────┬──────────┘
                │                  │                      │
                ▼                  ▼                      ▼
┌──────────────────────────── Domain ────────────────────────────────┐
│ entidades, enums, erros, InsurerAdapter, Clock                     │
└────────────────────────────▲───────────────────────────────────────┘
                             │ implementa
┌──────────────────────────── Infrastructure ───────────────────────┐
│ Container (composition root)                                       │
│ SqlAlchemyStore   FileEvidenceStore   SystemClock                  │
│ PluginRegistry    SessionRenewalManager   APScheduler              │
└───────────────┬──────────────────┬──────────────────────┬──────────┘
                │                  │                      │
                ▼                  ▼                      ▼
          SQLite/Postgres     data/evidence/        plugins/
                              data/sessions/        demo, bradesco
```

### Modelo de dados resumido

```text
Insurer 1─N Policy 1─N Installment 1─1 Pendency 1─N PendencyEvent
Insurer 1─N CollectionRun

Chave de deduplicação:
(kind, policy_number, installment_number, due_date)
```

O núcleo da coleta é plug-and-play. A camada de **sessão** não é: ela conhece “bradesco” explicitamente em `AUTO_RENEW_SLUGS`, nas rotas `/sessions/{slug}` e nos templates.

---

## 3. Fluxos ponta a ponta

### 3.1 Bootstrap e agendamento

```text
uvicorn corretor.main:app
  → create_app(Settings)
      → Container(settings)
          → Database
          → FileEvidenceStore
          → SystemClock
          → PluginRegistry(plugins/ + PLUGIN_PATHS)
          → SessionRenewalManager
  → lifespan
      → container.initialize()
          → init_db()             (create_all)
          → seed_demo()           (se SEED_DEMO=true)
      → start_scheduler()         (se ENABLE_SCHEDULER=true)
  → shutdown
      → scheduler.shutdown()
```

**Seed:** percorre apenas manifests `ready` e `requires_session=false`; cria a seguradora e faz a primeira coleta se ainda não houver sucesso. Na prática, hoje só o `demo`.

**Scheduler:**

```text
CronTrigger(
  day_of_week=SCHEDULER_DAYS,   # padrão mon-fri
  hour=SCHEDULER_HOUR,          # padrão 8
  minute=SCHEDULER_MINUTE,      # padrão 0
  timezone=TIMEZONE             # America/Sao_Paulo
)
  → Container.run_daily_job()
      → collect_all()
      → mark_overdue()
      → purge_evidence()
```

Arquivos: `infrastructure/container.py`, `infrastructure/scheduling.py`, `interfaces/web/app.py`, `interfaces/cli.py`.

---

### 3.2 Coleta — fluxo principal

Gatilhos:

- `POST /collect` — todas as seguradoras;
- `POST /collect/{slug}` — uma seguradora;
- `POST /plugins/{slug}/collect` — pela página Seguradoras;
- `python -m corretor.cli collect [slug|all]`;
- scheduler diário.

Sequência:

```text
Container.collect[_all]
  → ensure_insurer(slug)
  → CollectionService.collect(slug)
      → store.start_run(insurer_id, started)          # RUNNING
      → manifest.status == "disabled"? → AdapterNotConfigured
      → PluginRegistry.get(slug)                      # adapter novo por coleta
      → adapter.fetch_pending()
         ou adapter.fetch_pending_report()            # ReportedInsurerAdapter
      → normalize_items(items)
      → evidence.save(raw + normalized + completed_kinds + source_errors)
      → store.load_snapshot(insurer_id)
      → compute_diff(snapshot, items, completed_kinds)
      → store.apply_diff(...)                         # transação
      → store.finish_run(...)                         # SUCCESS | PARTIAL
      → store.set_insurer_run_times(...)
  → se NEEDS_ATTENTION: fluxo de renovação (seção 3.4)
```

#### Regras do diff (`application/logic/diff.py`)

| Situação | Resultado |
|---|---|
| Item novo | `DETECTADA` + evento “Coleta inicial” |
| Item ausente e tipo concluído na coleta | `is_active=False`; se status aberto → `REGULARIZADA` + evento |
| `REGULARIZADA`/`VENCIDA` reaparece | reabre como `DETECTADA` + evento |
| `DESCARTADA` reaparece | permanece `DESCARTADA` + evento “revisar manualmente” |
| Item existente e ativo | atualiza campos e preenche prazo/responsável se vazios |
| Fonte com erro/desligada | não regulariza o tipo não verificado |

#### Status da execução

```text
RUNNING
  ├→ SUCCESS          coleta completa
  ├→ PARTIAL          alguma fonte falhou, outra concluiu
  ├→ NEEDS_ATTENTION  sessão expirada
  └→ FAILED           qualquer outra falha
```

Em falha, os dados anteriores são preservados. `PARTIAL` só regulariza `completed_kinds`.

---

### 3.3 Bradesco — seleção do adapter

`plugins/bradesco/plugin.py`:

```text
BRADESCO_MODE=api
  → BradescoApiAdapter

BRADESCO_MODE=auto
  ├→ configuração completa de API (client_id, CNPJ, CPF, segredo)
  │    → BradescoApiAdapter
  └→ caso contrário
       → BradescoAdapter (HTML + Playwright + state.json)

BRADESCO_MODE=html
  → BradescoAdapter
```

#### Fallback HTML

```text
BradescoAdapter._validate_config()
  ├→ nenhuma fonte habilitada?        → AdapterNotConfigured
  ├→ endpoint ausente?                → AdapterNotConfigured
  └→ state.json ausente?              → AdapterSessionExpired

sync_playwright()
  → Chromium/Chrome headless
  → context com storage_state
  → _collect_sources()

    PARCELA (se BRADESCO_COLLECT_PARCELAS=true)
      → GET BRADESCO_ENDPOINT (JSON)
      → map_payload()
      → situacaoSistemas, parcelas, segurado, apólice, parcela, vencimento...

    PROPOSTA (se BRADESCO_COLLECT_PROPOSALS=true)
      → GET BRADESCO_PROPOSALS_ENDPOINT (HTML)
      → parse_proposals_html()
      → tabela #propostas-pendentes ou .tab-propostas
      → linhas tr[data-proposta]
      → valida data-qtd-propostas-pendentes
      → map_proposal_row()

  → AdapterFetchResult(items, completed_kinds, errors)
```

- HTTP 401/403 ou redirect para login → `AdapterSessionExpired`;
- erro de uma fonte → entra em `errors` e a coleta vira `PARTIAL`;
- nenhuma fonte concluída → `AdapterError` → `FAILED`;
- CPF do payload é ignorado; não é persistido.

#### API oficial

```text
BradescoApiAdapter.fetch_pending()
  → _validate()
  → httpx.Client(cert, CA bundle, verify TLS, timeout)
  → _get_token()
      → POST token_url/ com client_credentials
      → segredo de env ou keyring
      → cache em memória
  → _post_pendentes()
      → POST /pendentes
      → cnpjProvedor, cpfCnpjCorretor, featureToggle
      → Bearer token
  → 401/403? renova token e tenta uma vez
  → map_api_payload()
  → completed_kinds = {PROPOSTA}
```

Limitação atual: a API é só de **Propostas Pendentes**. Ela não coleta `PARCELA`; se `BRADESCO_MODE=api` e `BRADESCO_COLLECT_PARCELAS=true`, a flag de parcelas é ignorada.

---

### 3.4 Renovação de sessão e login automático

```text
Coleta retorna NEEDS_ATTENTION
  → Container verifica:
      slug ∈ AUTO_RENEW_SLUGS
      SESSION_RENEWAL_ENABLED
      BRADESCO_AUTO_LOGIN_ENABLED
      credenciais disponíveis (keyring ou env)
  ├→ wait_for_renewal=True (CLI, /plugins)
  │    → renewal.auto_renew()
  │    → se success: repete a coleta uma vez
  │
  └→ wait_for_renewal=False (/collect)
       → renewal.start(auto=True)
       → retorna outcome com renewal_started=True
       → UI faz polling em /renewal/{slug}/status
       → quando success:
            hx-post /collect/{slug}?auto_renew=false
```

#### Worker manual (`tools/renew_bradesco.py`)

```text
abre navegador visível
  → exige DISPLAY
  → aguarda URL /arealogada estável + menu autenticado
  → salva storage_state atomicamente
  → grava data/sessions/bradesco-renewal.json
```

#### Worker automático (`tools/auto_login_bradesco.py`)

```text
lê credenciais do keyring ou env
  → abre navegador headless
  → rejeita cookies
  → seleciona perfil Corretor
  → preenche CNPJ na primeira página
  → detecta:
       success
       captcha        → status captcha, não contorna
       credentials    → status credentials
       password       → preenche CPF + senha
       first_page_password → senha na primeira página
       layout inesperado   → erro + screenshot
  → sucesso: salva state.json
```

Controles:

- lock em memória impede dois workers;
- cooldown padrão de 300s após falha automática;
- renovação manual ignora cooldown;
- “Forçar expiração” remove `state.json` e o resultado;
- todas as rotas de `/sessions`, inclusive `/renewal/{slug}/status`, exigem loopback por padrão (`SESSION_RENEWAL_LOCAL_ONLY=true`).

---

### 3.5 Operação no painel

| Fluxo | Como funciona |
|---|---|
| Painel | `GET /` ou partial `GET /dashboard`; filtros por seguradora, tipo, status e busca; padrão `ABERTAS` |
| HTMX | filtros ficam fora do bloco trocado; `hx-get="/"`; busca com debounce de 400 ms |
| Coleta | botão “Atualizar dados” → `POST /collect`; retorna partial com mensagem |
| Coleta individual | pill/painel de atenção → `POST /collect/{slug}` |
| Vencidas | botão “Atualizar vencidas” → `POST /mark-overdue` |
| Workflow inline | select na linha → `POST /pendencies/{id}/status` → troca a `<tr>` |
| Detalhe | `GET /pendencies/{id}`; formulário completo + histórico de eventos |
| Salvar tratamento | `POST /pendencies/{id}` → redirect `?saved=1` |
| Planilha | `GET /planilha` com as 14 colunas operacionais |
| CSV do painel | `GET /export.csv` com filtros atuais |
| CSV da planilha | `GET /export-planilha.csv` com filtros atuais |
| Coletas | `GET /runs`, últimas 50 |
| Seguradoras | `GET /plugins`; manifests, erros, órfãs, saúde e “Coletar agora” |
| Conexões | `GET /sessions`; status, renovação manual/automática, expiração |
| Saúde | `GET /health` e `/healthz`; JSON com banco, seguradoras e erros de plugin |

#### Estados de saúde (`application/dto/insurer_health.py`)

```text
active=false                          → DESATIVADA
última run RUNNING                    → EM_EXECUCAO
última run NEEDS_ATTENTION            → AGUARDANDO_INTERVENCAO
última run PARTIAL                    → PARCIAL
última run FAILED                     → FALHA
sem last_success_at                   → SEM_COLETA
last_success_at < stale_before        → DESATUALIZADA
caso contrário                        → EM DIA
```

---

### 3.6 Workflow e `mark_overdue`

```text
DETECTADA ──→ EM_ANALISE ──→ AVISADA ──→ REGULARIZADA
     │             │            │
     └─────────────┴────────────┴──────→ DESCARTADA
     └─────────────┴────────────┴──────→ VENCIDA

VENCIDA é aplicada quando:
  status ∈ {DETECTADA, EM_ANALISE, AVISADA}
  e due_date < hoje
```

Hoje **não há validação de transição**: qualquer status pode ir para qualquer status. Também não há autor nem justificativa obrigatória para `DESCARTADA` — isso está previsto para a Etapa 2.

---

### 3.7 Plugin discovery

```text
PluginRegistry.discover()
  → varre plugins/ e PLUGIN_PATHS
  → ignora diretórios iniciados por "_"
  → exige manifest.yaml + plugin.py
  → valida AdapterManifest
  → importa plugin.py dinamicamente
  → chama create_adapter(manifest, context)
  → valida fetch_pending()
  → registra slug único

Plugin quebrado:
  → entra em registry.errors
  → aparece em /plugins
  → não derruba a aplicação
```

Regras de coleta:

- `ready`: entra na coleta automática;
- `discovery`: coleta manual permitida com aviso;
- `disabled`: bloqueado.

---

### 3.8 Evidências

```text
Toda coleta:
  data/evidence/{run_id:06d}-{slug}.json
    run_id
    insurer_slug
    saved_at
    error
    payload:
      raw
      normalized
      completed_kinds
      source_errors

Falha antes do fetch:
  JSON apenas com error/error_type

Expurgo:
  purge_evidence()
    → EVIDENCE_RETENTION_DAYS (padrão 90)
    → remove por mtime
```

---

## 4. Inventário de rotas

| Rota | Ação | Observação |
|---|---|---|
| `GET /` | Painel completo ou partial HTMX | status padrão `ABERTAS` |
| `GET /dashboard` | Partial do painel | sempre fragmento |
| `POST /collect` | Coleta todas | renovação em background |
| `POST /collect/{slug}` | Coleta uma | renovação em background |
| `POST /mark-overdue` | Marca abertas vencidas | retorna painel atualizado |
| `GET /pendencies/{id}` | Detalhe | 404 se não existir |
| `POST /pendencies/{id}` | Salva tratamento | redirect 303 |
| `POST /pendencies/{id}/status` | Atualiza status inline | retorna `<tr>` |
| `GET /planilha` | Visão operacional | filtros via query |
| `GET /export-planilha.csv` | CSV operacional | `;` + BOM |
| `GET /export.csv` | CSV do painel | filtros atuais |
| `GET /runs` | Histórico | últimas 50 |
| `GET /plugins` | Seguradoras | manifests + saúde |
| `POST /plugins/{slug}/collect` | Coleta manual | espera renovação |
| `GET /sessions` | Conexões | loopback por padrão |
| `POST /sessions/{slug}/renew` | Renovação manual | abre navegador |
| `POST /sessions/{slug}/auto-login` | Login automático | headless |
| `POST /sessions/{slug}/expire` | Força expiração | remove state |
| `GET /sessions/{slug}/renew/status` | Polling da renovação | partial |
| `GET /renewal/{slug}/status` | Polling pós-coleta | dispara recoll |
| `GET /health`, `/healthz` | Saúde | JSON; 503 se banco indisponível (ver achado) |

---

## 5. CLI

| Comando | Efeito |
|---|---|
| `init-db` | cria tabelas e diretório de evidências |
| `seed` | cria demo e faz primeira coleta |
| `collect [slug\|all]` | coleta manual; tenta renovação e repete |
| `mark-overdue` | aplica `VENCIDA` |
| `purge-evidence` | aplica retenção |
| `plugins` | lista manifests e erros |
| `scheduler` | roda agendador em primeiro plano |
| `credentials set/status/clear bradesco` | gerencia keyring |

Ferramentas auxiliares:

- `tools/discover_portal.py` — descoberta assistida, captura rede/HTML/trace/state;
- `tools/capture_bradesco_parcelas.py` — captura específica de parcelas em atraso;
- `tools/renew_bradesco.py` — renovação manual;
- `tools/auto_login_bradesco.py` — login automático.

---

## 6. Achados da auditoria

### P1 — Corrigir antes do modo sombra

#### 6.1 Filtro e resumo “Vencidas” ignoram `VENCIDA`

**Onde:**

- `infrastructure/persistence/store.py:469-475` — filtro `VENCIDAS`
- `infrastructure/persistence/store.py:524-533` — `summary.overdue`

**Problema:** ambos usam:

```python
workflow_status.in_(OPEN_VALUES) and due_date < today
```

Mas `mark_overdue()` converte as pendências para `VENCIDA`, que **não pertence** a `OPEN_VALUES`. Resultado: depois do job diário, elas somem do filtro “Vencidas” e do card “Vencidas”.

**Confirmado com banco temporário:**

```text
antes do mark_overdue:
  total=5, ABERTAS=5, filtro VENCIDAS=4, summary.overdue=4

depois do mark_overdue:
  total=5, ABERTAS=1, filtro VENCIDAS=0, summary.overdue=0
```

**Impacto:** uma parcela vencida deixa de aparecer na fila padrão e também no filtro que deveria encontrá-la. Pelo `AGENTS.md`, `VENCIDA` “ainda exige ação”; hoje ela fica visível apenas em “Todas” ou no status explícito `VENCIDA`. É o risco mais direto de “parcela esquecida”.

**Sugestão:** o filtro `VENCIDAS` deve incluir `VENCIDA` e, se o produto quiser antecipar o vencimento antes do job, também `open + due_date < today`. O card e o `summary.overdue` devem usar a mesma regra. Adicionar teste de filtro e resumo depois de `mark_overdue`.

---

#### 6.2 `/health` pode devolver 500 em vez de 503 com banco indisponível

**Onde:** `interfaces/web/routes/health.py:22-23`

```python
database_ok = container.db.ping()
health = store.list_insurer_health(container.stale_before())
```

Se o banco estiver fora, o `ping()` retorna `False`, mas a linha seguinte executa uma consulta e levanta `OperationalError`. O `status_code=503` nunca é alcançado; a resposta vira 500.

**Impacto:** sondas de infraestrutura e runbooks que esperam 503 recebem 500; o contrato documentado no `AGENTS.md` não é cumprido.

**Sugestão:** retornar imediatamente o JSON com `database=false`, listas vazias e `503` quando `database_ok` for falso; só consultar a saúde das seguradoras se o banco estiver disponível. Adicionar teste com `ping=False` e consulta indisponível.

---

### P2 — Confiabilidade e arquitetura

#### 6.3 Não existe lock de coleta

**Onde:** `infrastructure/container.py:103-167`, `application/services/collection_service.py:71-141`, `interfaces/web/routes/dashboard.py:58-168`, `interfaces/web/routes/plugins.py:63-83`.

O scheduler tem `max_instances=1`, mas isso protege apenas o job agendado. Web, CLI e scheduler podem iniciar a mesma coleta ao mesmo tempo. Consequências:

- duas execuções `RUNNING` para a mesma seguradora;
- duas chamadas ao portal;
- duas tentativas de inserir a mesma política/parcela;
- `IntegrityError` em PostgreSQL por causa das constraints únicas;
- uma execução pode falhar apenas por concorrência.

**Sugestão:** lock por `slug` (em memória para instância única ou lock de banco para múltiplas instâncias), com retorno explícito “coleta já em andamento”.

#### 6.4 Execução travada em `RUNNING` não é reconciliada

**Onde:** `collection_service.py:82-85` e `175-207`; `application/dto/insurer_health.py:24-25`; `domain/enums/insurer_state.py:43-50`.

Se o processo morrer entre `start_run()` e `finish_run()`, a execução fica `RUNNING` para sempre. `InsurerState.RUNNING.needs_attention` é `False`, então:

- o painel mostra “Em execução”;
- `/health` pode retornar `status: ok`;
- não há watchdog nem rotina de startup que marque a execução como interrompida.

**Sugestão:** na inicialização (ou antes de cada coleta), marcar runs `RUNNING` mais antigas que um limite como `FAILED` com erro “execução interrompida”; incluir esse estado em “Precisa de atenção”. Testar com run órfã.

#### 6.5 Coleta automática não cria seguradora para plugin novo `ready`

**Onde:** `collection_service.py:143-173`; `container.py:72-86`.

`collect_all()` percorre `store.list_active_insurers()`. Se um plugin for promovido a `ready` mas ainda não tiver linha em `insurers`, ele é ignorado silenciosamente. O `seed_demo()` também ignora `requires_session=true`, então um Bradesco promovido a `ready` só será coletado automaticamente após um `collect bradesco` manual.

**Sugestão:** ou criar automaticamente as seguradoras dos manifests `ready` no startup/job diário, ou documentar que a promoção exige coleta manual prévia. Teste de “plugin ready sem insurer” deve definir o comportamento esperado.

#### 6.6 Erro de validação de uma fonte do Bradesco derruba a coleta inteira

**Onde:** `plugins/bradesco/adapter.py:74-97`; `plugins/bradesco/proposals.py:123-159`; `plugins/bradesco/mapping.py:120-140`.

`_collect_sources()` captura apenas `AdapterError` por fonte. Os parsers levantam `ValidationError`, que é irmão de `AdapterError` (ambos herdam de `DomainError`), não subclasse. Portanto, uma única proposta malformada faz o `ValidationError` escapar e a execução inteira vira `FAILED`, mesmo que a outra fonte tenha concluído.

**Impacto:** perde-se a resiliência projetada para `PARTIAL`: uma linha ruim derruba também os dados bons da outra fonte.

**Sugestão:** capturar `ValidationError` (ou `DomainError`, preservando `AdapterSessionExpired`) por fonte e transformar em `errors`, mantendo `completed_kinds` da fonte que concluiu. Adicionar teste com HTML inválido + parcelas válidas.

#### 6.7 Renovação de sessão é hardcoded no Bradesco

**Onde:** `container.py:29`; `infrastructure/renewal.py`; `interfaces/web/routes/sessions.py:88-136`; `templates/sessions.html`.

`AUTO_RENEW_SLUGS = frozenset({"bradesco"})`; o `SessionRenewalManager` conhece URL, state path e resultado do Bradesco; as rotas rejeitam qualquer slug diferente de `bradesco`; os templates têm blocos específicos.

Isso contraria o requisito de que adicionar seguradora não exija mudança no núcleo. A Allianz, se exigir sessão, vai obrigar a alterar `container`, rotas, templates e o manager.

**Sugestão:** criar uma porta de renovação por plugin (`SessionRenewer`/capability `requires_session`) e manter o manager apenas como orquestrador genérico. Para o MVP atual é aceitável, mas deve entrar no backlog antes da segunda seguradora.

#### 6.8 `/plugins/{slug}/collect` bloqueia a requisição durante o login automático

**Onde:** `interfaces/web/routes/plugins.py:63-83`; `infrastructure/renewal.py:168-186`.

O `/collect` usa renovação em background e polling. Já o `/plugins/{slug}/collect` usa `wait_for_renewal=True`, podendo segurar a requisição por `bradesco_auto_login_timeout_s + 60` (padrão até ~180s). Isso ocupa um worker do servidor e pode estourar timeout de proxy.

**Sugestão:** padronizar o fluxo de background + polling também em `/plugins`, ou reduzir o timeout e devolver imediatamente “renovação iniciada”.

---

### P3 — Dívida conhecida e robustez

#### 6.9 Workflow sem validação de transição, autor ou justificativa

`store.update_pendency()` e `update_status()` aceitam qualquer status. O PRD exige justificativa para `DESCARTADA` e auditoria com autor; hoje o evento registra a transição, mas não o motivo nem o usuário. Está previsto na Etapa 2, mas é bom registrar como bloqueio para uso multiusuário.

#### 6.10 Limite silencioso de 1.000 linhas

`store.list_pendencies()` aplica `.limit(1000)` sem avisar. Painel, planilha e os dois CSVs podem truncar dados. O `docs/UX-REVIEW.md` já aponta isso; falta paginação ou indicação explícita de truncamento.

#### 6.11 Evidência bruta pode ser sobrescrita em falha posterior

**Onde:** `collection_service.py:94-103` e `185-205`; `file_evidence_store.py:24`.

O arquivo é `{run_id}-{slug}.json`. Se a coleta salva a evidência bruta e depois falha em `apply_diff`/`finish_run`, o `_fail()` salva uma segunda evidência com o mesmo nome, sobrescrevendo o snapshot bruto. Para auditoria, o ideal é preservar os dois (sufixo `.error.json` ou merge do payload).

#### 6.12 Modo API x interface de sessão

Com `BRADESCO_MODE=api`, a coleta não usa `state.json`, mas:

- `/sessions` marca Bradesco como “expirada” se o arquivo não existe (`sessions.py:57-63`);
- `/plugins` mostra “Conexão do Bradesco: não encontrada” (`plugins.html:63-70`);
- o manifest continua `requires_session: true`;
- o modo `auto` escolhe API se a configuração parecer completa, sem fallback para HTML em caso de falha da API;
- `BRADESCO_COLLECT_PARCELAS=true` é ignorado no modo API.

**Sugestão:** a UI deve considerar o modo efetivo do adapter; validar/normalizar a combinação de flags no startup; decidir explicitamente se haverá fallback API → HTML.

#### 6.13 `POST /pendencies/{id}` e `/status` podem devolver 500

`PendencyService.update()` e `update_status()` levantam `NotFoundError`, mas as rotas não capturam. Um POST para ID inexistente retorna 500 em vez de 404. O GET de detalhe já trata 404.

#### 6.14 Superfície de ações sem autenticação/CSRF

O guard de loopback cobre `/sessions`, mas não `/collect`, `/collect/{slug}`, `/plugins/{slug}/collect` nem as alterações de pendência. Esses endpoints podem disparar coleta, renovação e login automático. Para o MVP local isso é aceitável, mas **não exponha o app em rede** antes da Etapa 2. Atenção também ao `request.client.host` atrás de proxy: sem confiar em `X-Forwarded-For` de forma segura, todo request pode parecer loopback.

#### 6.15 Sem migrations

`Database.create_all()` não altera tabelas existentes. Qualquer mudança de schema exigirá migração manual ou Alembic (Etapa 4).

#### 6.16 Evidência sem screenshot/trace

O `docs/PLANO.md` marca como “Parcial”: falhas de navegador salvam JSON, mas não screenshot/trace da coleta. Os workers de login salvam screenshot em caso de layout inesperado, mas a coleta HTML não.

#### 6.17 Outros pontos menores

- `summary()` recebe `stale_before` e não usa.
- Em falha, `last_run_at` é gravado com o horário de início, não de término.
- Exportações CSV não neutralizam fórmulas (`=`, `+`, `-`, `@`) — risco baixo de CSV injection ao abrir no Excel.
- `boleto_url` não valida esquema `http(s)` antes de virar link.
- O `manifest.yaml` do Bradesco descreve “Parcelas em atraso”, mas o padrão coleta Propostas (`BRADESCO_COLLECT_PARCELAS=false`).

---

## 7. Cobertura de testes

**Bem coberto:**

- idempotência da coleta;
- regularização por ausência;
- falha preserva dados;
- `PARTIAL` por `completed_kinds`;
- sessão expirada;
- renovação e cooldown;
- loader de plugins e isolamento de plugin quebrado;
- parsers Bradesco HTML/API;
- workflow e eventos;
- filtros HTMX;
- CSV/planilha;
- `/sessions` com loopback.

**Lacunas relevantes:**

- filtro e resumo `VENCIDAS` após `mark_overdue`;
- `/health` com banco indisponível (503);
- concorrência de coletas;
- run órfã em `RUNNING`;
- plugin `ready` sem linha em `insurers`;
- `ValidationError` em uma fonte Bradesco gerando `PARTIAL`;
- evidência sobrescrita;
- POST de pendência inexistente (404);
- modo API sem `state.json` na UI;
- teste E2E real do portal (depende de credenciais e fica fora da suíte).

---

## 8. Ordem sugerida de correção

1. **P1:** corrigir filtro/card “Vencidas” e `/health` 503; adicionar testes.
2. **P2:** lock de coleta + reconciliação de `RUNNING` órfão.
3. Definir e implementar a criação automática de seguradora para plugin `ready`.
4. Melhorar isolamento de erro por fonte no Bradesco.
5. Padronizar `/plugins/{slug}/collect` em background.
6. Antes da segunda seguradora: desacoplar renovação de sessão do Bradesco.
7. Etapa 2: autenticação, CSRF, transições auditáveis, watchdog e alertas.
8. Etapa 4: Alembic/Postgres e deploy.

---

## 9. Conclusão

O sistema já cobre o fluxo completo de **coleta → normalização → diff → persistência → painel → tratamento → exportação → evidência**, com boa separação de camadas e testes acima da média para um MVP. Os fluxos estão implementados e são rastreáveis no código.

O ponto que mais merece atenção **antes de iniciar o modo sombra** é o comportamento de `VENCIDA`: hoje o operador pode perder de vista exatamente as parcelas mais críticas. Em seguida, a confiabilidade (lock, run órfã, `/health`) e o desacoplamento da sessão.
