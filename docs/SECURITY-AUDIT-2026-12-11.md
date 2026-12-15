# Auditoria de Segurança — Corretor RPA

- **Data:** 2026-12-11
- **Escopo:** código-fonte, configuração local, dependências e superfície web do painel.
- **Modo:** somente leitura. Nenhum código ou configuração foi alterado durante a auditoria.
- **Ambiente observado:** painel em `127.0.0.1:8000`; `ENVIRONMENT=development`;
  `ENABLE_SCHEDULER=false`.

## Resumo executivo

Os controles básicos estão bem implementados: não há SQL injection, XSS ou command
injection evidente; segredos não estão versionados; o keyring usa SecretService;
o gate de loopback bloqueia acesso remoto direto; e os headers de segurança estão
presentes.

Os riscos remanescentes mais importantes são:

1. **DNS rebinding** contorna o modelo “local-only” porque o header `Host` não é
   validado (AUD-01).
2. **Credenciais, cookies de sessão e PII estão legíveis por outros usuários
   locais** por causa das permissões de `.env` e `data/` (AUD-02).
3. **A retenção de PII não é aplicada quando o scheduler está desligado**
   (AUD-03), e screenshots de falha do auto-login podem conter CPF/CNPJ (AUD-04).

Recomendação: tratar AUD-01 e AUD-02 como P0 antes de qualquer nova exposição do
painel, mesmo em LAN. A autenticação/CSRF completa continua sendo pré-requisito
da Etapa 2 para acesso remoto.

## Método

- Revisão manual de rotas, middlewares, templates, CSV, plugins, credenciais,
  sessões, evidências e tools Playwright.
- `uvx bandit -q -r src tools -f txt`: 8 ocorrências **Low**, 0 **Medium/High**.
  As ocorrências foram triadas como subprocess sem shell, falsos positivos de
  string e tratamento amplo de exceções em limpeza de navegador.
- Consulta OSV para 18 pacotes PyPI e para `htmx 2.0.4`: nenhuma vulnerabilidade
  conhecida.
- `uv run pytest -q`: suíte completa passou.
- `uv run ruff check .` e `uv run ruff format --check .`: limpos.
- Verificação de segredos/PII em arquivos rastreados e histórico do Git.
- Teste com `TestClient` simulando `Host`/`Origin` de domínio atacante.
- Inspeção de permissões (`stat`) de `.env`, `data/`, banco, evidências e sessões.
- Inspeção da porta de escuta (`ss`) e do processo do painel.

## Achados

### AUD-01 — Alto — DNS rebinding: `Host` não é validado

**Onde:**

- `src/corretor/interfaces/web/access.py:19-21` — gate baseado apenas em
  `request.client.host`.
- `src/corretor/interfaces/web/app.py:86-99` — verificação de `Origin` contra o
  header `Host`.
- `src/corretor/interfaces/web/app.py:116-126` — gate de painel local.
- `tests/interfaces/test_security.py:73-91` — testa `Origin`, mas não testa
  `Host` forjado.

**Problema:** o gate de loopback considera o IP do socket; o middleware de
`Origin` compara `Origin` com `Host`. Em DNS rebinding, o atacante serve a página
no mesmo domínio e porta do painel; após a troca do DNS para `127.0.0.1`, a
conexão nasce local e `Host`/`Origin` são ambos do domínio do atacante. Os dois
gates passam.

**Evidência (TestClient simulando socket local):**

```text
GET /              Host: attacker.example:8000 -> 200
POST /mark-overdue Host+Origin attacker.example:8000 -> 200
GET /export.csv    Host: attacker.example:8000 -> 200
POST /mark-overdue Origin cruzado -> 403
```

**Impacto:** uma página maliciosa aberta no navegador da máquina pode ler
pendências/PII, exportar CSV, alterar status, disparar coletas, abrir o navegador
de login e expirar a sessão. O `Origin` não resolve porque, após o rebinding, a
requisição é “same-origin” para o navegador.

**Recomendação:** validar `Host` antes do gate de loopback, com allowlist de
`localhost`, `127.0.0.1`, `[::1]` e hosts explicitamente configurados
(`TrustedHostMiddleware` ou middleware próprio). Adicionar teste de regressão
para `Host: attacker.example:8000` esperando 400/403. Considerar também um token
CSRF completo na Etapa 2 como defesa em profundidade.

---

### AUD-02 — Alto/Médio — Credenciais, cookies e PII legíveis por outros usuários locais

**Onde:**

- `.env` (configuração local).
- `data/corretor.db`.
- `data/sessions/*.json`.
- `data/evidence/*.json`.
- `data/discovery/`.
- `tools/auto_login_bradesco.py`, `tools/renew_bradesco.py`,
  `tools/discover_portal.py`, `tools/capture_bradesco_parcelas.py`.
- `src/corretor/infrastructure/evidence/file_evidence_store.py:31`.
- `src/corretor/infrastructure/renewal.py:59-62`.
- `src/corretor/infrastructure/persistence/database.py:17-18`.

**Problema:** os arquivos são criados com o `umask` padrão (002 no ambiente
observado), resultando em permissões de grupo/mundo. O `.env` contém credenciais
reais preenchidas do Bradesco e credenciais legadas `ALLIANZNET_*` que o código
não lê mais. O `.env` também tem chaves duplicadas (linhas 28/31/32 e 68-71);
a última vence.

**Permissões observadas:**

| Arquivo/diretório | Permissão | Conteúdo |
|---|---|---|
| `.env` | `0664` | credenciais reais preenchidas |
| `senha` | `0664` | não aberto; apenas permissão verificada |
| `links.txt` | `0664` | não aberto; contém dados sensíveis |
| `data/corretor.db` | `0644` | PII e dados financeiros |
| `data/sessions/allianz.json` | `0664` | 6 cookies de sessão |
| `data/evidence/*.json` | `0664` | PII/dados de portal |
| `data/` e subpastas | `0775` | escrita pelo grupo |
| `/home/gustavo` | `0755` | permite travessia por outros usuários |

**Impacto:** outro usuário local pode ler credenciais do portal, cookies de
sessão e PII. Como o `.env` é gravável pelo grupo, também pode alterar
`PLUGIN_PATHS` e obter execução de código no próximo startup. O keyring usa
SecretService (bom), mas o `.env` contém cópia em texto claro.

**Recomendação:**

```bash
chmod 600 .env senha links.txt
find data -type d -exec chmod 700 {} +
find data -type f -exec chmod 600 {} +
```

Além disso:

- remover as credenciais legadas `ALLIANZNET_*` e deduplicar o `.env`;
- aplicar `umask 077` no startup do app e nos scripts;
- gravar evidências, `state.json` e resultados de renovação com modo `0600`;
- adicionar aviso no startup quando `.env`/`data/` estiverem abertos;
- não usar diretórios `0775` para dados sensíveis.

---

### AUD-03 — Médio — Retenção de PII não roda com o scheduler desligado

**Onde:**

- `src/corretor/infrastructure/container.py:174-208` — `purge_evidence()` e
  `run_daily_job()`.
- `src/corretor/infrastructure/container.py:210-222` — scheduler.
- `.env` — `ENABLE_SCHEDULER=false`.
- `tools/discover_portal.py:83-85` — expurgo de descobertas.
- `tools/capture_bradesco_parcelas.py` — grava HTML/payloads sem expurgo.

**Problema:** o expurgo de evidências e screenshots só acontece no job diário,
que depende do scheduler, ou manualmente via `purge-evidence`. Com
`ENABLE_SCHEDULER=false`, os dados podem ultrapassar os 90 dias configurados.
`data/discovery/` só é expurgado quando `discover_portal` roda; a tool
`capture_bradesco_parcelas` grava capturas com PII e não aplica retenção.

**Recomendação:** executar expurgo no startup e/ou após cada coleta, incluindo
`data/discovery`; adicionar teste com arquivos antigos e scheduler desligado.

---

### AUD-04 — Médio — Screenshot de falha do auto-login pode conter CPF/CNPJ

**Onde:**

- `tools/auto_login_bradesco.py:99-105` — `_capture_screenshot`.
- `tools/auto_login_bradesco.py:270-274` — captura após preencher credenciais.
- `tools/auto_login_bradesco.py:207` — remoção apenas no sucesso.
- `src/corretor/infrastructure/container.py:176-181` — expurgo de `*.png`.

**Problema:** em falha de layout/timeout depois de preencher CPF e senha, a tool
salva screenshot full-page em `data/sessions/*.png` com permissão padrão. O
screenshot pode conter CPF/CNPJ e permanece até nova tentativa ou expurgo.

**Recomendação:** não capturar full-page após digitar credenciais; capturar
apenas viewport/trecho seguro ou redigir; gravar sempre `0600`; e expurgar
screenshots de falha com prazo curto.

---

### AUD-05 — Médio/Baixo — URLs de erro podem carregar tokens de sessão

**Onde:**

- `tools/auto_login_bradesco.py:119` — inclui `page.url` no erro.
- `src/corretor/plugins/bradesco/adapter.py:142` — inclui URL da resposta.
- `src/corretor/interfaces/web/templates/partials/runs_table.html` — exibe
  `run.error`.
- `src/corretor/interfaces/web/templates/sessions.html` — exibe mensagem de
  renovação.

**Problema:** URLs de portal podem conter `token=`, `session=`, `code=` ou
parâmetros equivalentes. Essas mensagens são persistidas em JSON/banco e
exibidas em `/runs` e `/sessions`.

**Recomendação:** criar helper de redação de URL (reutilizar a ideia de
`_safe_url` do `discover_portal.py`) e aplicá-lo antes de persistir/exibir.
Manter o valor bruto apenas na evidência local, se necessário.

---

### AUD-06 — Baixo — CSP permissiva

**Onde:**

- `src/corretor/interfaces/web/app.py:41-47`.
- `src/corretor/interfaces/web/templates/sessions.html:50`.
- `src/corretor/interfaces/web/templates/partials/dashboard_content.html:21`.

**Problema:** a CSP permite `'unsafe-inline'` em `script-src`/`style-src` e
libera `cdn.jsdelivr.net` e `fastapi.tiangolo.com`, que não são usados. Há
handlers inline (`onsubmit`, `onclick`). Não é explorável sozinho, mas enfraquece
a defesa em profundidade.

**Recomendação:** mover handlers para um `app.js` local, remover domínios não
usados e retirar `'unsafe-inline'`; adicionar teste do header.

---

### AUD-07 — Baixo — Neutralização de CSV incompleta

**Onde:** `src/corretor/interfaces/web/csv_safety.py:5-14`.

**Problema:** a checagem considera apenas o primeiro caractere. Valores com
espaço à esquerda ou `\n` antes de `=`, `+`, `-` ou `@` podem escapar em alguns
leitores de planilha. O risco é baixo, mas a correção é barata.

**Recomendação:** incluir `\n` e testar `value.lstrip()` (ou prefixar
apóstrofo quando o primeiro caractere não-branco for um prefixo de fórmula).

---

### AUD-08 — Baixo — Configuração “fail-open”

**Onde:**

- `src/corretor/infrastructure/config/settings.py:20` — default
  `environment="development"`.
- `src/corretor/interfaces/web/app.py:72` — docs habilitadas fora de produção.
- `src/corretor/infrastructure/config/settings.py:16` — `extra="ignore"`.

**Problema:** se o deploy esquecer `ENVIRONMENT=production`, `/docs`, `/redoc` e
`/openapi.json` ficam abertos. O `.env` atual está `development`. Chaves de
segurança com erro de digitação são silenciosamente ignoradas.

**Recomendação:** default `production` ou warning explícito no startup; validar
configurações críticas.

---

### AUD-09 — Informativo / estrutural

- **Sem autenticação/autorização e sem CSRF completo:** previsto para a Etapa 2;
  é o bloqueio para qualquer acesso em LAN/rede. O gate local não substitui
  autenticação.
- **Plugins são código confiável:** `PLUGIN_PATHS` executa `plugin.py` em
  processo e o contexto inclui segredos. Tratar como “instalar software”;
  restringir permissões de diretório e revisar plugins de terceiros.
- **Dados em repouso sem criptografia:** SQLite, evidências e `state.json` ficam
  em texto claro. Para LGPD, avaliar disco/volume criptografado, backup seguro e
  retenção.

## Controles verificados como adequados

- **SQL injection:** queries SQLAlchemy parametrizadas; único SQL cru é
  `SELECT 1`.
- **XSS:** Jinja com autoescape; `safe_url` aceita apenas `http(s)`; boleto é
  sanitizado na normalização e no render; não há `|safe` com dado de usuário.
- **Command injection:** `subprocess.Popen` com lista de argumentos, sem
  `shell=True`.
- **Segredos:** keyring SecretService, `SecretStr`, nenhum segredo real em
  arquivo rastreado/histórico; `.env`, `data/`, `links.txt` e `senha` estão no
  `.gitignore`.
- **Gate de loopback:** acesso remoto direto bloqueado; `X-Forwarded-For` não
  burla; `Origin` de terceiro retorna 403.
- **Headers:** `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`,
  `Permissions-Policy`, CSP, HSTS quando HTTPS e `no-store` para HTML/CSV.
- **CSV/boleto/busca:** neutralização básica de fórmulas, bloqueio de
  `javascript:` e escape de `%`/`_` na busca.
- **Plugins:** `yaml.safe_load`, slug com regex, plugin quebrado isolado.
- **Dependências:** sem vulnerabilidades conhecidas nos pacotes consultados.

## Plano de correção sugerido

### P0 — antes de qualquer nova exposição

- [x] AUD-01: validar `Host` e adicionar teste de DNS rebinding.
      Corrigido em 2026-12-14 com `PANEL_ALLOWED_HOSTS` e middleware de
      rejeição de host (403), incluindo `/health`.
- [x] AUD-02: corrigir permissões de `.env`, `data/`, `senha` e `links.txt`;
      aplicar `umask 077` e escrita `0600`; remover legado/deduplicar `.env`.
      Corrigido em 2026-12-14: helper de escrita privada aplicado a evidências,
      banco, sessões, resultados de renovação, screenshots e tools; aviso no
      startup para permissões abertas; `.env` limpo e permissões locais
      ajustadas.
- [x] AUD-03: rodar expurgo no startup/coleta e incluir `data/discovery`.
      Corrigido em 2026-12-14 (startup, pós-coleta, CLI e retenção também em
      `capture_bradesco_parcelas`).
- [x] AUD-04: redigir/minimizar screenshots de falha do auto-login.
      Corrigido em 2026-12-14: sem screenshot após credenciais digitadas ou no
      fallback manual; retenção curta (`SCREENSHOT_RETENTION_DAYS=7`) e modo
      `0600`.

### P1 — correções baratas

- [x] AUD-05: redigir URLs em erros persistidos/exibidos.
      Corrigido em 2026-12-14 com `redact_url`/`redact_urls` em adapters,
      collection, tools, managers de renovação e templates (defesa também para
      registros antigos).
- [x] AUD-06: endurecer CSP e remover handlers inline.
      Corrigido em 2026-12-14: `static/app.js` (confirmação sem `onsubmit`),
      `<progress>` no lugar de `style=`, `includeIndicatorStyles: false` do
      HTMX, CSP sem `'unsafe-inline'` nem domínios externos.
- [x] AUD-07: completar neutralização de CSV.
      Corrigido em 2026-12-14 (espaços/controles à esquerda e `\n`).
- [x] AUD-08: tornar configuração fail-safe e validar chaves críticas.
      Corrigido em 2026-12-14: `ENVIRONMENT` default `production`, valores
      validados e `extra="forbid"` (chaves desconhecidas falham).

### P2 — Etapa 2

- [ ] Autenticação, papéis e CSRF completo.
- [ ] Revisão formal de LGPD (mapa de dados, acessos, descarte).
- [ ] Criptografia/backup e modelo de confiança de plugins.

## Limitações

- Não houve teste dinâmico contra os portais reais das seguradoras.
- Não foi executado E2E Playwright nesta auditoria.
- A checagem de dependências foi uma consulta OSV aos pacotes principais, não um
  SCA completo de todo o lockfile.
- Permissões de arquivo foram observadas em um instante; devem ser revalidadas
  após mudanças de deploy/umask.
- `senha` e `links.txt` não foram abertos, conforme a regra do `AGENTS.md`.

## Referências

- `BACKLOG.md` — backlog de segurança anterior (SEC-01 a SEC-14).
- `AUDITORIA-FLUXOS.md` — auditoria de fluxos e achados de confiabilidade.
- `docs/DEPLOY.md` — runbook de exposição de rede.
- `AGENTS.md` — regras de segurança e definição de pronto.
