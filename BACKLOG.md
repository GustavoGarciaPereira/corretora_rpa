# Backlog de Segurança — Corretor RPA

> **Fonte:** auditoria de segurança de 2026-12-07 (análise manual do código + scans
> de vazamento de segredos/PII e de superfície web), comparada ao planejado em
> `AGENTS.md`, `docs/PRD.md` e `docs/PLANO.md`.
>
> **Resultado da auditoria:** sem vazamento real de segredo/PII em código
> rastreado, histórico do git, docs ou testes; sem injeção de SQL/XSS/comando.
> Os controles prometidos nas Etapas 0–1 (keyring, read-only, loopback,
> retenção, fail-loud) estão implementados e testados. Os itens abaixo cobrem os
> riscos remanescentes, em ordem de prioridade.
>
> **Regra:** toda correção entra com teste (caminho de erro incluído) e segue a
> Definição de Pronto (`AGENTS.md §12`). Nenhum item aqui altera o escopo do
> produto — são controles de segurança da operação.

## Como usar

| Campo | Significado |
|---|---|
| **P0** | Fazer antes de expor o painel além do localhost (mesmo em LAN) |
| **P1** | Correção barata; entrar em qualquer entrega da Etapa 1/2 |
| **P2** | Robustez/higiene; agendar sem urgência |
| **Status** | `a fazer` → `em andamento` → `concluído` |

---

## P0 — Antes de expor a rede

### SEC-01 — Renovação de sessão disparável fora do gate de loopback
- **Problema:** a restrição de loopback (`require_local_access`) cobre apenas o
  router `/sessions`. Mas `POST /collect`, `POST /collect/{slug}` e
  `POST /plugins/{slug}/collect` também iniciam **login automático no portal**
  via `_start_auto_renew` — sem checagem de origem. Num deploy exposto, um IP
  qualquer dispara tentativas de login (o cooldown de 300s mitiga, não impede).
- **Referência:** `src/corretor/interfaces/web/routes/sessions.py:12-29`,
  `routes/dashboard.py:58,122`, `routes/plugins.py:63`,
  `src/corretor/infrastructure/container.py:91-101`.
- **Ação:** exigir `require_local_access` (ou auth, quando existir) sempre que
  `auto_renew` for acionado — não só nas rotas `/sessions`.
- **Aceite:** request externa com `auto_renew` não inicia worker de login
  (testado com `TestClient` e `session_renewal_local_only=true`); loopback
  continua funcionando.
- **Esforço:** 0,5 dia. **Status:** concluído

### SEC-02 — POSTs de mudança de estado sem verificação de Origin (drive-by)
- **Problema:** 9 rotas POST mudam estado sem token CSRF nem checagem de
  `Origin`/`Referer`. Não há cookie de sessão (o que limita o dano), mas uma
  página maliciosa aberta num navegador **da máquina do servidor** envia
  `POST http://127.0.0.1:8000/sessions/bradesco/expire` (deleta a sessão) ou
  `/renew` (abre navegador) e o socket nasce em `127.0.0.1`, passando no gate.
- **Referência:** rotas POST em `routes/dashboard.py`, `routes/pendencies.py`,
  `routes/sessions.py`, `routes/plugins.py`.
- **Ação:** middleware leve de verificação de `Origin` (mesma origem ou
  ausente em POST de formulário HTMX) nas rotas de estado; token CSRF
  completo fica para a autenticação da Etapa 2.
- **Aceite:** POST com `Origin` de terceiro é rejeitado (400/403); fluxo HTMX
  normal e testes existentes continuam passando.
- **Esforço:** 0,5–1 dia. **Status:** concluído

### SEC-03 — Bypass do gate de loopback atrás de reverse proxy no mesmo host
- **Problema:** o gate usa `request.client.host` (endereço do socket). Com
  nginx/proxy na mesma máquina, todo request chega como `127.0.0.1` e o gate
  vale zero. O app não lê `X-Forwarded-For` (bom contra spoof), mas também não
  tem configuração de trusted-proxy.
- **Referência:** `routes/sessions.py:12-29`, `src/corretor/interfaces/web/app.py`.
- **Ação:** se houver proxy, rodar uvicorn com `--proxy-headers` +
  `forwarded-allow-ips` apontando só para o proxy; documentar no runbook de
  deploy (Etapa 4) que o painel **não** pode ser publicado sem auth (Etapa 2).
- **Aceite:** cenário proxy documentado com comando exato de deploy e teste
  demonstrando o comportamento; sem proxy, nada muda.
- **Esforço:** 0,5 dia (documentação + validação). **Status:** concluído

---

## P1 — Correções baratas

### SEC-04 — Fechar `/docs`, `/redoc` e `/openapi.json` em produção
- **Problema:** FastAPI criado com a documentação automática habilitada e
  exposta sem auth.
- **Referência:** `src/corretor/main.py:3`, `src/corretor/interfaces/web/app.py:42`.
- **Ação:** `FastAPI(..., docs_url=None, redoc_url=None, openapi_url=None)`
  quando `environment != "development"` (ou setting dedicada).
- **Aceite:** em produção, os três endpoints devolvem 404; em dev, seguem
  ativos. Teste cobre os dois modos.
- **Esforço:** 0,5 h. **Status:** concluído

### SEC-05 — Validar scheme do `boleto_url` antes de renderizar
- **Problema:** `href="{{ p.boleto_url }}"` sem validação de scheme. Uma URL
  `javascript:...` devolvida pelo portal executaria no clique do operador.
  Autoescape não protege contra scheme perigoso.
- **Referência:** `src/corretor/interfaces/web/templates/partials/row.html:49`,
  `templates/detail.html:42`; origem do dado em
  `plugins/bradesco/mapping.py` / `api_mapping.py`.
- **Ação:** sanitizar na normalização (`application/logic/normalization.py`):
  aceitar apenas `http://`/`https://` (ou vazio); descartar o resto.
- **Aceite:** adapter que devolve `javascript:alert(1)` não gera link no painel
  (célula sem âncora) e o item entra normal; testes de mutação do campo.
- **Esforço:** 0,5 dia. **Status:** concluído

### SEC-06 — Sanitizar corpo de erro da API antes de persistir
- **Problema:** `api_adapter.py` recorta 200 chars do corpo de resposta de erro
  e persiste em `collection_runs.error`, exibido em `/runs`. O corpo pode ecoar
  dados do portal.
- **Referência:** `src/corretor/plugins/bradesco/api_adapter.py:194`,
  `templates/partials/runs_table.html:27`.
- **Ação:** persistir apenas status HTTP + classe de erro (o corpo fica só na
  evidência JSON, que tem retenção de 90 dias); ou mascarar dígitos longos.
- **Aceite:** erro de API registrado mostra `HTTP 500` etc., sem trecho do
  corpo; evidência JSON continua com o detalhe.
- **Esforço:** 2 h. **Status:** concluído

### SEC-07 — Incluir screenshots de renovação na retenção
- **Problema:** screenshots de falha do login automático podem conter
  CPF/CNPJ digitados na tela e ficam em `data/sessions/*.png`, fora do expurgo
  (que só cobre `data/evidence`).
- **Referência:** `tools/auto_login_bradesco.py:95-122,264-268`,
  `src/corretor/infrastructure/evidence/file_evidence_store.py:38-53`.
- **Ação:** no sucesso da renovação, apagar screenshot anterior; no expurgo
  diário, remover `data/sessions/*.png` com `mtime` além da retenção; avaliar
  não capturar full-page após digitar credenciais.
- **Aceite:** screenshot de teste com data antiga é removido pelo
  `purge-evidence`; renovação bem-sucedida não deixa screenshot órfão.
- **Esforço:** 0,5 dia. **Status:** concluído

---

## P2 — Robustez e higiene

### SEC-08 — Lock de coleta e rotas bloqueantes
- **Problema:** `POST /plugins/{slug}/collect` segura a request até ~180s
  esperando renovação; coletas concorrentes sem lock abrem N navegadores
  Playwright em paralelo (esgotamento de recursos).
- **Referência:** `routes/plugins.py:69`,
  `src/corretor/infrastructure/renewal.py:168-180`.
- **Ação:** lock por slug em `CollectionService` (coleta em andamento devolve
  `409`/mensagem amigável); alinhar `/plugins/*/collect` ao padrão não-bloqueante
  de `POST /collect` (renovação em segundo plano + polling).
- **Aceite:** segunda coleta simultânea do mesmo slug não abre navegador
  duplicado; `pytest` cobre o lock.
- **Esforço:** 1 dia. **Status:** concluído

### SEC-09 — Neutralizar injeção de fórmula no CSV
- **Problema:** campos exportados (`insured_name`, `producer`, `action`,
  `alerts`...) não são neutralizados para células iniciadas por `=`, `+`, `-`,
  `@` — planilha aberta no Excel pode executar fórmula.
- **Referência:** `src/corretor/interfaces/web/routes/export.py:52-71`,
  `routes/planilha.py:68-86`.
- **Ação:** prefixar apóstrofo ou espaçar células iniciadas por esses
  caracteres na exportação.
- **Aceite:** célula `=SOMA(...)` no nome não vira fórmula no export (teste com
  fixture maliciosa).
- **Esforço:** 2 h. **Status:** concluído

### SEC-10 — Escapar wildcards da busca textual
- **Problema:** `%` e `_` do termo `q` não são escapados no `ilike` — o usuário
  alarga o padrão de busca (impacto cosmético, sem escape de dados).
- **Referência:** `src/corretor/infrastructure/persistence/store.py:484-491`.
- **Ação:** escapar `\%` e `\_` com `escape="\"` no `ilike`.
- **Aceite:** busca por `100%` casa literalmente; testes atualizados.
- **Esforço:** 1 h. **Status:** concluído

### SEC-11 — Aviso em log quando a verificação TLS da API está desligada
- **Problema:** `BRADESCO_API_VERIFY_TLS=false` desliga a verificação TLS
  silenciosamente (knob documentado, mas sem sinalização).
- **Referência:** `src/corretor/infrastructure/config/settings.py:92`,
  `plugins/bradesco/api_adapter.py:115`.
- **Ação:** logar `warning` uma vez por processo quando o adapter inicializar
  com `verify_tls=False`.
- **Aceite:** log de warning aparece no teste do caminho.
- **Esforço:** 0,5 h. **Status:** concluído

### SEC-12 — Política de descarte para `data/discovery/`
- **Problema:** capturas de descoberta (até 343 MB cada; `page.html`,
  `page.png`, `state.json` com cookies, `trace.zip`) ficam locais
  indefinidamente, cobertas apenas por `.gitignore`.
- **Referência:** `tools/discover_portal.py`, `data/discovery/`.
- **Ação:** `--retention-days` na tool de descoberta (padrão 30) + nota no
  `tools/README.md` sobre conteúdo sensível; nunca versionar.
- **Aceite:** execução com retenção remove capturas antigas; README atualizado.
- **Esforço:** 0,5 dia. **Status:** concluído

### SEC-13 — Filtro de máscara de CPF pronto para a UI
- **Problema:** o domínio não persiste CPF (auditado e correto), então hoje não
  há vazamento — mas o PRD exige mascarar quando CPF existir, e não há filtro
  implementado para o dia em que algum campo CPF chegar à UI.
- **Referência:** `src/corretor/interfaces/web/filters.py`; exigência em
  `docs/PRD.md:71` e `AGENTS.md §3`.
- **Ação:** filtro `mask_cpf` (`123.***.***-01`) registrado no Jinja, com
  teste; usar somente quando um campo CPF entrar no painel.
- **Aceite:** filtro existe, testado e documentado; painel continua sem CPF.
- **Esforço:** 1 h. **Status:** concluído

### SEC-14 — Migrar conteúdo de `links.txt` para o keyring (manual)
- **Problema:** `links.txt` contém CPF do usuário em texto claro no disco.
  Regra do AGENTS §3 já proíbe copiá-lo; a auditoria confirmou a presença de
  dado sensível no arquivo. Não é risco de repositório (nunca commitado),
  apenas higiene local.
- **Ação (decisão do dono):** mover credenciais/URLs com identificação para o
  keyring/gerenciador de senhas e reduzir `links.txt` a URLs públicas.
- **Status:** pendente (manual; depende do dono e não altera código)

---

## Coberto pela Etapa 2 (não duplicar)

Estes itens estão **planejados formalmente** em `docs/PLANO.md` (Etapa 2) e
resolvem as causas-raiz de SEC-01/02/03 e a exposição de `/health` e detalhes
de erro em `/runs`/`/sessions`:

- [ ] Autenticação e papéis (operador/gestor/produtor) — pré-requisito para
  qualquer acesso remoto;
- [ ] Token CSRF completo (substitui a verificação leve de Origin);
- [ ] Alerta de watchdog com canal definido (`STALE_AFTER_HOURS` já implementado
  em `/health` e no painel);
- [ ] Revisão formal de LGPD (mapa de dados, acessos, descarte).

## Desvios cosméticos observados (sem ação obrigatória)

- CLI usa `print` para stdout (interface de linha, só mensagens de status) —
  AGENTS §10 pede "nunca print"; aceitável como saída de interface.
- `/health` público expõe slugs/estados das seguradoras (sem stacktrace) —
  aceitável como sonda de infra; mitiga-se com auth (Etapa 2).

## Notas da re-auditoria (2026-12-07)

Verificadas as correções de SEC-01–SEC-13 no código e nos testes. Notas
menores para acompanhar (sem bloqueio):

- **Lock de coleta é por processo.** `DEFAULT_COLLECTION_LOCKS` protege dentro
  de um único processo; com `uvicorn --workers N` cada worker teria seu lock.
  O deploy recomendado é single-process (`docs/DEPLOY.md`); antes de adotar
  múltiplos workers (Etapa 4), mover o lock para recurso compartilhado
  (arquivo/porta) ou centralizar a coleta em um processo dedicado.
- **`collect_all` pula seguradora com coleta em andamento** (log `info`, sem
  `CollectionOutcome` na rodada). Comportamento consciente; o watchdog de
  `STALE_AFTER_HOURS` cobre a janela. Reavaliar se o pulo silencioso causar
  confusão no painel.
- **`ENVIRONMENT` tem default `development`** — se o deploy esquecer de setar
  `production`, as docs automáticas ficam abertas. Coberto pelo checklist de
  `docs/DEPLOY.md`; considerar alerta em log quando `environment != production`
  e `session_renewal_local_only=false`.
- **Capturas de descoberta só são expurgadas ao rodar `discover_portal`**
  (retenção de 30 dias na própria tool). Para higiene automática, adicionar
  `purge_capture_dirs` ao job diário na Etapa 4.

---

## Histórico

| Data | Evento |
|---|---|
| 2026-12-07 | Backlog criado a partir da auditoria de segurança (147 testes verdes, `ruff` limpo; nenhum vazamento real encontrado) |
| 2026-12-07 | SEC-01–SEC-13 implementados com testes de caminho de erro (197 testes verdes, `ruff` limpo). SEC-03 documentado em `docs/DEPLOY.md`; SEC-14 permanece manual e depende do dono |
| 2026-12-07 | Validação E2E com Playwright em servidores dev/prod isolados: gate de loopback (origem LAN 403), `Origin` externo 403, docs 404 em produção, `boleto_url` sem link, CSV neutralizado, lock concorrente e erro de API sem PII na UI |
| 2026-12-07 | Re-auditoria completa: SEC-01–SEC-13 verificados no código e nos testes (197 testes verdes, `ruff` limpo); nenhuma regressão de segurança introduzida. Notas menores registradas (lock por processo, `collect_all` pula coleta em andamento, default de `ENVIRONMENT`, expurgo de descobertas) |
