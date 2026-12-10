# Backlog — Integração das Plataformas de Seguradoras

> **Projeto:** Corretor RPA
> **Data:** 2026-12-01
> **Status:** planejamento; nenhum item é compromisso comercial até validação de acesso e termos de uso.
> **Escopo:** integrar, em modo somente leitura, os portais das seguradoras ao painel consolidado.
> **Premissa:** "plataformas" neste documento significa **portais de seguradoras**. A integração com ERP/CRM fica em uma trilha separada (seção 10).
> **Fontes:** `docs/PRD.md`, `docs/PLANO.md`, `AGENTS.md`, `docs/adapters/bradesco.md`, `docs/adapters/bradesco-api.md`, `docs/UX-REVIEW.md`.
> **Regra de segurança:** nunca ler ou copiar `links.txt` ou `senha`; credenciais somente em keyring/Vault; nenhum segredo ou PII neste arquivo.

---

## 1. Resumo executivo

O produto já tem a fundação (Etapa 0) e o Bradesco em descoberta avançada. O gargalo para integrar novas plataformas não é a arquitetura de plugins, e sim:

1. **acesso comercial e jurídico** a cada portal;
2. **descoberta técnica** de login, MFA/captcha, endpoints e layout;
3. **validação em modo sombra** antes de promover o plugin;
4. **resiliência** a mudanças de HTML e sessão;
5. **segurança/LGPD** antes de expor o painel para a equipe.

A ordem recomendada é: **fechar o Bradesco → criar os habilitadores → integrar a Allianz → integrar a Porto → avaliar SulAmérica/novas**. Uma plataforma estável por vez, sem ampliar a cobertura antes de provar a operação diária.

### 1.1 O que significa "plataforma integrada"

Uma plataforma só entra no backlog como **integrada** quando cumprir todos os critérios:

- [ ] Plugin com `manifest.yaml` válido, `status: ready` e capability `read_only`.
- [ ] Seguradora ativa no banco (`insurers.active = true`).
- [ ] Coleta diária de segunda a sexta, no fuso `America/Sao_Paulo`.
- [ ] Snapshot completo; falha ou leitura parcial nunca vira lista vazia.
- [ ] Dados normalizados no painel, com tipo `PARCELA` ou `PROPOSTA`.
- [ ] Evidência por execução (JSON; screenshot/trace em falha quando houver navegador).
- [ ] Saúde da coleta visível (`OK`, `FALHA`, `PARCIAL`, `AGUARDANDO_INTERVENCAO`, `DESATUALIZADA`, `SEM_COLETA`).
- [ ] Testes de contrato e fixtures anonimizadas.
- [ ] Testes de mutação de HTML quando a extração for via DOM.
- [ ] Modo sombra de **3 dias úteis consecutivos** com 100% de correspondência com a conferência manual.
- [ ] Runbook de falha/sessão e retenção de evidências definidos.
- [ ] Nenhuma credencial em código, log, banco, `.env` commitado ou documentação.

### 1.2 Estratégia de coleta (ordem obrigatória)

1. **API/integração oficial**.
2. **Endpoint interno (XHR/JSON)** capturado no portal.
3. **DOM com seletores semânticos** e fallback por campo.
4. **Receita declarativa** (`mode: recipe`) para reduzir deploy em mudanças de layout.
5. **LLM** apenas no futuro, nunca como caminho principal, com PII mascarada, saída estruturada e validação humana.

### 1.3 Métricas de sucesso por plataforma

| Métrica | Meta |
|---|---|
| Correspondência no modo sombra | 100% das pendências manuais no painel por 3 dias úteis |
| Falso "sem pendências" por falha | 0 |
| Detecção de falha | Na mesma execução, com status explícito |
| Correção de layout simples | Até 1 dia útil, preferencialmente por configuração |
| Coleta diária em dias úteis | ≥ 95% de execuções bem-sucedidas ou parciais justificadas |
| Tempo manual economizado | ≥ 90% do tempo de conferência nos portais |

---

## 2. Status atual

| Plataforma | Estratégia | Autenticação | Cobertura atual | Status | Bloqueio principal |
|---|---|---|---|---|---|
| **Bradesco** | API oficial (standby) + fallback HTML | Login/senha + reCAPTCHA; renovação assistida e login automático | Propostas Pendentes (ativa); Parcelas em Atraso (implementada, flag `false`) | `discovery`; adapter HTML em uso; API implementada sem credenciais | Modo sombra, promoção do manifest e onboarding comercial da API |
| **Allianz** | A descobrir (API > XHR > DOM) | A descobrir (MFA/captcha/certificado?) | Nenhuma | Não iniciada | Acesso, termos de uso e descoberta |
| **Porto** | A descobrir | A descobrir | Nenhuma | Não iniciada | Depende da Allianz estável; acesso e descoberta |
| **SulAmérica** | A descobrir | A descobrir | Nenhuma | Apenas citada em simulação de UX; não validada | Prioridade de negócio, acesso e termos |
| **Nova seguradora** | Template `_template` | A descobrir | Nenhuma | Template existe | Checklist de onboarding |

> O Bradesco é a única plataforma real em operação assistida. As demais não devem entrar em produção antes de repetir o mesmo ciclo de descoberta, sombra e promoção.

---

## 3. Legenda

### Prioridade

| Sigla | Significado |
|---|---|
| **P0** | Bloqueia a operação atual ou a segurança; tratar agora |
| **P1** | Necessário para a próxima plataforma ou para expor o painel com segurança |
| **P2** | Importante, mas depois da base estabilizada |

### Esforço

| Sigla | Referência |
|---|---|
| **P** | Pequeno: até ~1 dia |
| **M** | Médio: 2–3 dias |
| **G** | Grande: 1 semana ou mais |

### Status

`Concluído` · `Em andamento` · `Planejado` · `Bloqueado` · `Descoberta` · `Não iniciado` · `Descartado`

---

## 4. Habilitadores (transversais)

> **Onda 0 concluída em 2026-12-01:** INT-000 a INT-004 implementados e
> cobertos por testes. O modo sombra e a promoção do Bradesco continuam
> pendentes (BRA-07/BRA-08).

### INT-000 · Governança da coleta pelo manifest · P0 · M · Concluído

**Problema:** hoje `collect_all()` considera apenas `insurers.active`; um plugin `discovery` ou `disabled` pode entrar na rotina automática.

**Aceite:**

- [x] Coleta automática (scheduler e "Coletar agora" global) considera somente plugins `status: ready` e seguradoras ativas.
- [x] `collect_all()` filtra pelo manifest e registra no log por que uma seguradora foi ignorada.
- [x] Coleta explícita por slug (`collect bradesco`, botão por seguradora) continua permitida para `discovery`, com aviso; `disabled` é bloqueado.
- [x] `seed_demo()` continua ignorando plugins que exigem sessão ou não estão `ready`.
- [x] Teste cobre `ready`, `discovery` e `disabled`.

**Depende:** —  
**Referência:** `docs/PLANO.md` item 1.2.

### INT-001 · Coleta em dias úteis · P0 · P · Concluído

**Problema:** o scheduler e o CLI não restringem a coleta a dias úteis.

**Aceite:**

- [x] `SCHEDULER_DAYS=mon-fri` (padrão) no `.env.example`.
- [x] Scheduler web e CLI usam a mesma configuração de dias.
- [x] Teste verifica o `CronTrigger` de segunda a sexta e o job diário (`collect_all` + `mark_overdue` + expurgo).
- [x] Documentação explica como rodar uma coleta manual fora da janela.

**Depende:** —  
**Referência:** `docs/PLANO.md` item 1.3.

### INT-002 · Coleta parcial (`PARTIAL`) por fonte · P0 · G · Concluído

**Problema:** se uma fonte da mesma seguradora falha (ex.: Parcelas) e outra conclui (ex.: Propostas), hoje a coleta inteira falha ou pode regularizar pendências que não foram verificadas.

**Aceite:**

- [x] Contrato opcional `fetch_pending_report() -> AdapterFetchResult` com `items`, `completed_kinds` e `errors`, sem quebrar plugins que ainda usam `fetch_pending()`.
- [x] `compute_diff` só regulariza pendências dos tipos concluídos; fonte que falhou ou está desligada não resolve nada.
- [x] Uma fonte OK + outra com erro = `PARTIAL`, com evidência e erro por fonte.
- [x] Todas as fontes habilitadas falham = `FAILED`.
- [x] Sessão expirada = `AGUARDANDO_INTERVENCAO` (não `PARTIAL`).
- [x] Painel, CLI e `/health` distinguem `PARTIAL` de `FAILED`.
- [x] Testes cobrem: sucesso total, parcial com Propostas OK/Parcelas falhando, parcial inverso, ambas falhando, sessão expirada e não-regularização indevida.

**Depende:** INT-000.  
**Referência:** `docs/PLANO.md` item 1.3.

### INT-003 · Retenção de evidências e LGPD · P0 · M · Concluído

**Aceite:**

- [x] `EVIDENCE_RETENTION_DAYS=90` (padrão) no `.env.example`.
- [x] `FileEvidenceStore.purge_older_than()` remove evidências antigas por data de modificação.
- [x] Expurgo roda no job diário e no comando `corretor purge-evidence`.
- [x] Teste cobre arquivo antigo removido, arquivo recente preservado e diretório inexistente.
- [x] Evidência de `PARTIAL` registra fontes concluídas e erros.
- [x] Documentação corrige a afirmação de que a retenção "ainda não está implementada".
- [x] Nenhum CPF é persistido no domínio; nomes de segurados são PII e ficam sob a retenção.

**Depende:** INT-002.  
**Referência:** `docs/PLANO.md` item 1.4.

### INT-004 · Proteção do `/sessions` · P0 · M · Concluído

**Problema:** a página abre navegador na máquina do servidor e não tem autenticação.

**Aceite:**

- [x] `SESSION_RENEWAL_LOCAL_ONLY=true` por padrão.
- [x] Rotas de sessão, login automático, expiração e status de renovação só aceitam `127.0.0.1`/`::1`.
- [x] Acesso fora do loopback retorna `403` com mensagem clara.
- [x] Teste cobre bloqueio remoto e acesso local.
- [x] README/AGENTS documentam que a proteção definitiva é a autenticação da Etapa 2 e que `/collect` ainda pode disparar renovação.

**Depende:** INT-003.  
**Referência:** `docs/PLANO.md` item 1.4.

### INT-005 · Sessão e credenciais por plataforma · P1 · M · Planejado

**Objetivo:** generalizar o que hoje existe só para o Bradesco.

**Aceite:**

- [ ] Credenciais por portal no keyring/Vault ou fonte `env`, nunca em `.env` commitado.
- [ ] Login automático com lock (um worker por vez) e cooldown após falha.
- [ ] Se houver captcha/MFA, status `AGUARDANDO_INTERVENCAO` e renovação manual; nunca contornar.
- [ ] Renovação salva o `state.json`/token automaticamente e a coleta é repetida.
- [ ] Página de conexões lista status, última verificação e ação por portal.
- [ ] Nenhuma senha em argumento de linha de comando, log ou banco.
- [ ] Testes de credenciais ausentes, sessão expirada, lock e cooldown.

**Depende:** INT-004.  
**Referência:** AGENTS seção 9; `docs/adapters/bradesco.md`.

### INT-006 · Receita declarativa e fallback de seletores · P1 · G · Planejado

**Objetivo:** corrigir mudanças simples de layout sem deploy de código.

**Aceite:**

- [ ] Loader reconhece `mode: recipe` e lê `recipe.yaml` versionado por seguradora.
- [ ] Cada campo tem lista de seletores com fallback, nunca posição fixa.
- [ ] Colunas de tabela são mapeadas pelo texto do cabeçalho.
- [ ] Validação de schema e de negócio antes de gravar.
- [ ] Receita inválida não derruba a plataforma; plugin aparece em `/plugins` com erro.
- [ ] Testes com HTML mutado (classes, ordem de colunas, wrappers, labels).
- [ ] Documentação de como criar/ajustar uma receita.

**Depende:** INT-002 e INT-007.  
**Referência:** AGENTS seção 6; PLANO Etapa 3.

### INT-007 · Testes de mutação de HTML · P1 · M · Planejado

**Aceite:**

- [ ] Todo adapter DOM tem fixtures anonimizadas.
- [ ] Testes cobrem mudança de classe, ordem de colunas, wrapper extra e label alterado.
- [ ] Mudança de layout gera `FAILED`/`PARTIAL` explícito, nunca lista vazia.
- [ ] Teste de contagem de linhas contra o contador do portal.
- [ ] Testes de mutação fazem parte da definição de pronto de qualquer adapter DOM.

**Depende:** —  
**Referência:** AGENTS seção 6; PLANO Etapa 3.

### INT-008 · Observabilidade, watchdog e runbook · P1 · M · Planejado

**Aceite:**

- [ ] `/health` e `/healthz` mostram por seguradora: última execução, último sucesso, status e erro.
- [ ] Watchdog alerta falha, `PARTIAL` ou seguradora sem sucesso há mais de `STALE_AFTER_HOURS` (26h).
- [ ] Alerta interno definido (painel, e-mail, Telegram ou digest) — canal a decidir.
- [ ] Runbook: o que fazer em falha de portal, layout, sessão expirada e captcha/MFA.
- [ ] Evidência de falha com JSON e screenshot/trace quando houver navegador.

**Depende:** INT-002, INT-003.  
**Referência:** PLANO Etapa 2.

### INT-009 · Autenticação e papéis no painel · P1 · G · Planejado

**Aceite:**

- [ ] Login de operador, gestor e produtor.
- [ ] Operador/gestor veem toda a carteira; produtor vê somente seus clientes.
- [ ] Toda alteração registra autor, data, valores anteriores e novos.
- [ ] `/sessions` e ações de renovação protegidas por autenticação e/ou loopback.
- [ ] Testes de autorização e trilha de auditoria.

**Depende:** INT-004.  
**Referência:** PLANO Etapa 2.

### INT-010 · Infraestrutura de produção · P2 · G · Planejado

**Aceite:**

- [ ] Alembic antes de PostgreSQL; substituir `create_all` por migrações.
- [ ] PostgreSQL + Docker Compose com backup e restauração testada.
- [ ] HTTPS, IP fixo, segredos em cofre e `/sessions` sem exposição pública.
- [ ] Logs estruturados, métricas/Sentry e alerta de coleta parada.
- [ ] Mapa de dados pessoais, retenção e descarte seguro.

**Depende:** INT-009.  
**Referência:** PLANO Etapa 4.

### INT-011 · Integração com ERP/CRM · P2 · G · Planejado

**Aceite:**

- [ ] API de leitura + webhook/outbox idempotente.
- [ ] Autenticação, papéis e trilha de auditoria.
- [ ] Retry com idempotência; falha não perde evento.
- [ ] Monitoramento e runbook específicos.
- [ ] Nenhuma duplicidade ao reprocessar.

**Depende:** INT-009, INT-010 e definição do sistema destino.  
**Referência:** PLANO Etapa 5.

---

## 5. Bradesco — P0 — Em andamento

**Objetivo:** fechar a primeira plataforma em produção assistida e aprender o processo para as próximas.

**Estratégia:** API oficial quando as credenciais forem liberadas; fallback HTML com sessão assistida enquanto o onboarding comercial estiver em standby.

| ID | Entrega | P | E | Status | Depende | Critério de aceite resumido |
|---|---|---|---|---|---|---|
| **BRA-01** | API oficial de Propostas Pendentes | P0 | M | Bloqueado (onboarding) | Credenciais Bradesco | Credenciais no cofre; homologação validada; `BRADESCO_MODE=api`; payload e erros cobertos por teste; fallback HTML documentado |
| **BRA-02** | Propostas Pendentes via HTML | P0 | M | Concluído | Sessão salva | Parser valida contagem contra `data-qtd-propostas-pendentes`; fixture anonimizada; erro de layout gera `AdapterError` |
| **BRA-03** | Parcelas em Atraso via endpoint JSON | P1 | M | Legado (substituído pela BRA-13) | Endpoint e sessão | Mapeamento de todos os campos; validação de `situacaoSistemas`; teste de payload vazio e inválido |
| **BRA-04** | Login automático e renovação assistida | P0 | G | Concluído | Credenciais/keyring | Duas etapas; lock e cooldown; captcha/MFA não contornado; `state.json` salvo só após área logada |
| **BRA-05** | `PARTIAL` entre Propostas e Parcelas | P0 | M | Concluído | INT-002 | Uma fonte OK + outra com erro = `PARTIAL`; pendências da fonte falha não são regularizadas |
| **BRA-06** | Testes de mutação do HTML de Propostas | P1 | M | Concluído | INT-007 | Classes, ordem de colunas, wrapper e labels alterados continuam cobertos ou falham explicitamente |
| **BRA-07** | Modo sombra de 3 dias úteis | P0 | G | Em andamento (1/3 confirmado) | BRA-02/BRA-03 | 100% das pendências manuais no painel por 3 dias úteis consecutivos; divergências registradas em `docs/adapters/bradesco-consulta-expressa.md` |
| **BRA-08** | Promover manifest para `ready` | P0 | P | Planejado | BRA-07 | Manifest `ready`; scheduler e seed passam a considerar o plugin; decisão documentada |
| **BRA-09** | Decidir sobre `BRADESCO_COLLECT_PARCELAS` | P1 | P | Concluído (ligar a fonte consolidada) | BRA-13 | Decisão registrada; fonte entra no escopo diário, testes e sombra |
| **BRA-10** | Produção assistida | P0 | M | Planejado | BRA-08, INT-003, INT-004 | Coleta em dias úteis, evidência com retenção, `/sessions` protegido, runbook e monitoramento |
| **BRA-11** | Observabilidade do modo API/HTML | P1 | P | Planejado | BRA-01/BRA-02 | Log do modo usado; alerta em falha de autenticação; troca de modo documentada |
| **BRA-12** | Documentação final do adapter | P1 | P | Planejado | BRA-07/BRA-08 | `docs/adapters/bradesco.md` atualizado com decisões, riscos e resultados da sombra; sem credenciais |
| **BRA-13** | Consulta Expressa / Prestações Pendentes consolidada | P0 | G | Implementado e validado tecnicamente | Sessão e contrato | Parser por cabeçalho; janela de 90 dias; `completed_windows` no diff; Propostas desativadas; total comparado com os cards na sombra |

> **Validação técnica em 2026-12-01:** coleta real de Propostas via Playwright
> OK; Propostas + Parcelas OK em banco temporário (3 itens); reexecução
> idempotente; coleta só de Propostas preservou a `PARCELA`; falha simulada de
> Parcelas gerou `PARTIAL` sem regularizar o tipo não verificado. Ainda faltam
> os 3 dias úteis de sombra (BRA-07) e a promoção do manifest (BRA-08).
>
> **Descoberta e validação em 2026-12-06:** o fluxo direto **Consulta Expressa →
> Outras Consultas → Prestações Pendentes** foi mapeado e implementado. A
> consulta cobre 90 dias, paginou em 2 páginas e retornou 4 registros únicos. A
> coleta real com sessão nova deu `SUCCESS`, 4 itens; a segunda execução deu 0
> novos/0 resolvidos. O modal de expiração de senha é fechado em “Mais tarde” e
> a paginação localiza “PRÓXIMA PÁGINA” por texto. **Dia 1 da sombra em
> 2026-12-07:** `SUCCESS` via `/plugins`, 4 itens, 0 novos/0 resolvidos,
> distribuídos em `186/515` (1), `244/927` (2) e `244/990` (1); os cards por
> ramo confirmaram o total. Falta cumprir 08–09/12.

### Decisões e riscos do Bradesco

- **API oficial:** não é bloqueio para a operação; o HTML continua sendo o fallback até a liberação.
- **Captcha/MFA:** intervenção humana obrigatória; não automatizar.
- **Parcelas em Atraso:** a fonte consolidada da Consulta Expressa está ligada por padrão (janela de 90 dias); a coleta ramo a ramo e o endpoint JSON antigo ficam como legado. Validar volume, falso positivo e total na sombra.
- **Propostas x Parcelas:** são tipos distintos; o painel e a planilha já separam `PROPOSTA` e `PARCELA`.
- **Sessão:** o `state.json` expira; a renovação assistida e o login automático precisam de monitoramento.
- **PII:** o payload bruto do portal contém nome, CPF/CNPJ, e-mail e telefone; o domínio não persiste CPF, e as evidências seguem retenção.

---

## 6. Allianz — P1 — Próxima plataforma

**Objetivo:** repetir o ciclo do Bradesco na primeira nova seguradora, sem ampliar o escopo do produto.

**Premissa:** a Allianz é a primeira da Etapa 3 do `docs/PLANO.md`; o caminho de coleta só será definido depois da descoberta.

| ID | Entrega | P | E | Status | Depende | Critério de aceite resumido |
|---|---|---|---|---|---|---|
| **ALL-01** | Gate comercial e jurídico | P1 | P | Parcial (acesso confirmado) | Contato com a Allianz | Acesso de teste confirmado; termos de uso, responsável interno e política de credenciais ainda a validar |
| **ALL-02** | Descoberta assistida | P1 | M | Concluído (parcelas) | ALL-01 | Login manual; captura de URL final, frames, rede, screenshot, HTML e trace; documentação em `docs/adapters/allianz.md` sem credenciais |
| **ALL-03** | Decisão de estratégia | P1 | P | Concluído (CSV interno) | ALL-02 | Sem API oficial identificada; CSV do `GerarArquivoServlet` como fonte principal e HTML como fallback, registrado em `docs/adapters/allianz.md` |
| **ALL-04** | Mapeamento e validação | P1 | M | Concluído | ALL-03 | Campos para `RawInstallment`, tipo (`PARCELA`/`PROPOSTA`), apólice, parcela, vencimento, valor, produtor e boleto; regras de validação; mapa em `docs/adapters/allianz.md` (boleto não existe no CSV) |
| **ALL-05** | Implementação do adapter/receita | P1 | G | Concluído (validação real) | ALL-04, INT-006 | Plugin CSV com iteração `Ramo/Ramo BR`, snapshot completo e erros explícitos; validação real em 2026-12-10 com 3 itens |
| **ALL-06** | Fixtures e testes de contrato | P1 | M | Concluído | ALL-05 | Fixture CSV anonimizada; caminho feliz, sessão expirada, CSV inválido, colunas ausentes/extras e configuração |
| **ALL-07** | Testes de mutação de HTML | P1 | M | Parcial (CSV, sem DOM) | ALL-05, INT-007 | Reordenação/colunas extras do CSV cobertas; fallback DOM não implementado |
| **ALL-08** | Sessão e credenciais | P1 | M | Em andamento (sessão manual) | INT-005 | Login manual/automático conforme o portal; MFA/captcha sem bypass; renovação e status |
| **ALL-09** | Modo sombra de 3 dias úteis | P1 | G | Não iniciado | ALL-06/ALL-07 | 100% de correspondência com a conferência manual; divergências documentadas |
| **ALL-10** | Promoção para `ready` | P1 | P | Não iniciado | ALL-09 | Manifest `ready`; scheduler, seed e `/health` consideram o plugin |
| **ALL-11** | Produção assistida | P1 | M | Não iniciado | ALL-10, INT-003/INT-004/INT-008 | Coleta diária, evidência com retenção, alerta, runbook e acompanhamento |

> **Descoberta em 2026-12-10:** a tela **Parcelas Inadimplentes** foi mapeada
> em `docs/adapters/allianz.md`. A fonte principal é o CSV do
> `GerarArquivoServlet`, com 20 colunas e uma linha por parcela; a visão de
> totais entrega os pares `Ramo`/`Ramo BR` para iterar. No portfólio validado,
> havia 1 ramo (`1211 - Automóvel`) com 3 apólices/3 parcelas, e a soma do CSV
> conferiu com a tela. Sessão por `JSESSIONID` e `state.json`; sem captcha
> detectado; renovação ainda manual. Propostas ficam fora do escopo.
>
> **Validação real do plugin em 2026-12-10:** `SUCCESS` com 3 itens; a primeira
> coleta criou 3 pendências e a repetição deu 0 novas/0 resolvidas. Painel com
> 3 Allianz + 4 Bradesco. Falta a sombra de 3 dias úteis.

### Perguntas a responder na descoberta da Allianz

- Existe API oficial ou endpoint interno documentado?
  **Não foi identificada API oficial; o CSV interno do `GerarArquivoServlet`
  foi escolhido como fonte principal.**
- O login exige MFA, certificado digital ou captcha?
  **Não apareceu captcha na sessão de 10/12; MFA/certificado ainda não foi
  validado.**
- Há mais de um tipo de pendência (propostas, parcelas, sinistros)?
  **Sim; esta etapa cobre apenas `PARCELA` (Parcelas Inadimplentes).**
- O portal segmenta por ramo (Auto, Vida, Empresarial)?
  **Sim; a visão de totais lista os ramos com dados e o adapter deve iterar
  `Ramo`/`Ramo BR`; em 10/12 só havia `1211 - Automóvel`.**
- A sessão expira em quanto tempo?
  **A sessão é curta e exige renovação manual nesta etapa.**
- Há rate limit ou bloqueio por IP/datacenter?
  **Não testado.**
- Os termos de uso permitem automação somente leitura?
  **Ainda a validar (ALL-01).**

---

## 7. Porto — P1/P2 — Depois da Allianz estável

**Objetivo:** integrar a Porto somente depois que a Allianz estiver em produção assistida, para não repetir erros em duas frentes.

| ID | Entrega | P | E | Status | Depende | Critério de aceite resumido |
|---|---|---|---|---|---|---|
| **POR-01** | Priorização e gate comercial | P1 | P | Não iniciado | Allianz estável | Confirmação de que a Porto é a próxima; acesso e termos |
| **POR-02** | Descoberta assistida | P1 | M | Não iniciado | POR-01 | Mesmo roteiro da Allianz; documentação em `docs/adapters/porto.md` |
| **POR-03** | Decisão de estratégia | P1 | P | Não iniciado | POR-02 | API > XHR > DOM; decisão registrada |
| **POR-04** | Implementação e testes | P1 | G | Não iniciado | POR-03, INT-006/INT-007 | Adapter/receita, fixtures, contrato, mutação e caminhos de erro |
| **POR-05** | Sessão e credenciais | P1 | M | Não iniciado | INT-005 | Login, renovação, MFA/captcha sem bypass |
| **POR-06** | Modo sombra | P1 | G | Não iniciado | POR-04/POR-05 | 3 dias úteis com 100% de correspondência |
| **POR-07** | Promoção e produção assistida | P1 | M | Não iniciado | POR-06 | Manifest `ready`; scheduler, health, retenção e runbook |
| **POR-08** | Avaliar reuso de receita | P2 | P | Não iniciado | POR-04 | Se o portal for DOM, verificar se a receita existente cobre sem código novo |

> A Porto também aparece no `docs/UX-REVIEW.md` como cenário simulado; isso não substitui a descoberta real.

---

## 8. SulAmérica e novas plataformas — P2

### SUL-01 · Decisão de negócio · P2 · P

- [ ] Confirmar se a SulAmérica está na carteira e se justifica o esforço.
- [ ] Definir volume de apólices/parcelas e ganho operacional esperado.
- [ ] Se aprovada, seguir o mesmo gate da Allianz/Porto.

> A SulAmérica aparece apenas em uma simulação de UX, sem validação técnica. Não tratar como integração planejada até haver decisão explícita.

### NOVA-01 · Template para nova seguradora · P2 · P

- [ ] Copiar `src/corretor/plugins/_template/`.
- [ ] Ajustar `manifest.yaml`, `plugin.py` e `adapter.py`.
- [ ] Implementar `fetch_pending()` com snapshot completo.
- [ ] Rodar teste de contrato e adicionar fixtures anonimizadas.
- [ ] Seguir o checklist da seção 12.

### NOVA-02 · Critérios para aceitar uma nova plataforma no roadmap

- [ ] Acesso e termos de uso viáveis.
- [ ] Volume de pendências justifica o esforço.
- [ ] Estratégia de coleta definida (API/XHR/DOM).
- [ ] Responsável interno e janela de sombra acordados.
- [ ] Nenhuma dependência de bypass de MFA/captcha.

---

## 9. Sequência recomendada (ondas)

| Onda | Foco | Entregável | Critério de saída |
|---|---|---|---|
| **0** | Fechar o código da Etapa 1 | INT-000 a INT-004 | `pytest`, `ruff` e docs verdes; `/sessions` protegido; retenção ativa |
| **1** | Bradesco em produção assistida | BRA-05 a BRA-10 | Sombra de 3 dias; manifest `ready`; coleta diária; runbook |
| **2** | Generalizar e preparar a segunda plataforma | INT-005 a INT-008 | Sessão por portal, receita, mutação, observabilidade |
| **3** | Allianz | ALL-01 a ALL-11 | Sombra de 3 dias; manifest `ready`; produção assistida |
| **4** | Porto | POR-01 a POR-07 | Idem Allianz, sem regressão na coleta |
| **5** | Expor para a equipe | INT-009, INT-010 | Autenticação/papéis, Postgres/Docker, backup e monitoramento |
| **6** | Novas plataformas e ERP/CRM | SUL/NOVA, INT-011 | Uma plataforma por vez; integração idempotente |

### Regras de sequenciamento

1. Não iniciar a Allianz antes de o Bradesco estar em produção assistida.
2. Não iniciar a Porto antes de a Allianz estar estável.
3. Não expor o painel para a equipe antes de autenticação/papéis.
4. Não ligar `BRADESCO_COLLECT_PARCELAS` sem decisão operacional e validação.
5. Não promover manifest para `ready` sem 3 dias úteis de sombra.
6. Não implementar adapter DOM sem testes de mutação e fallback de seletores.

---

## 10. Trilha separada — ERP/CRM

Esta trilha não bloqueia a integração das seguradoras e só começa depois do painel estabilizado.

| ID | Entrega | P | E | Depende | Aceite |
|---|---|---|---|---|---|
| **ERP-01** | Definir sistema destino e interface | P2 | P | Decisão de negócio | ERP/CRM escolhido; API/webhook/arquivo definido; responsável |
| **ERP-02** | API de leitura | P2 | M | ERP-01 | Endpoints autenticados, paginação e filtros |
| **ERP-03** | Outbox/webhook idempotente | P2 | G | ERP-01 | Retry, idempotência e nenhum evento perdido |
| **ERP-04** | Auditoria e reprocessamento | P2 | M | ERP-03 | Trilha de eventos, reprocessar sem duplicar |
| **ERP-05** | Monitoramento e runbook | P2 | M | ERP-03 | Alerta de falha e procedimento de recuperação |

**Fora do MVP:** integração bidirecional. O MVP entrega painel próprio e exportação CSV; a integração com ERP/CRM é fase posterior.

---

## 11. Riscos e mitigação

| Risco | Impacto | Mitigação |
|---|---|---|
| Acesso comercial demora | Bloqueia a plataforma | Manter fallback HTML; iniciar conversa cedo; não prometer prazo |
| Termos de uso proíbem automação | Plataforma inviável | Validar juridicamente antes de implementar; documentar decisão |
| Layout do portal muda | Coleta falha ou fica incorreta | API/XHR primeiro; receita com fallbacks; testes de mutação; evidência de falha |
| Sessão expira ou exige captcha/MFA | Coleta para | Renovação assistida/automática, `AGUARDANDO_INTERVENCAO`, sem bypass |
| Coleta falha e parece "sem pendências" | Perda de comissão/cobertura | `FAILED`/`PARTIAL` explícitos; nunca lista vazia; preservar dados anteriores |
| `PARTIAL` regulariza o que não foi verificado | Dado incorreto | `compute_diff` com `completed_kinds`; testes de não-regularização |
| PII em evidências/logs | Risco LGPD | Retenção 90 dias, acesso restrito, sem CPF no domínio, revisão de logs |
| Plugin `discovery` entra na rotina | Coleta instável | Manifest gating; scheduler e web só `ready` |
| Exposição do `/sessions` | Renovação disparada por terceiros | Loopback por padrão; autenticação na Etapa 2 |
| Muitas plataformas ao mesmo tempo | Regressões e suporte | Uma por vez; critérios de saída por onda |
| IP de datacenter bloqueado | Portal inacessível | IP fixo, testes de conectividade, agente local se necessário |
| Rate limit / anti-bot | Coleta bloqueada | Respeitar limites, agendar em horário adequado, não burlar proteções |

---

## 12. Checklist de onboarding de uma nova plataforma

Copiar para cada nova seguradora:

### Acesso e conformidade

- [ ] Contato comercial e responsável interno definidos.
- [ ] Termos de uso e política de automação validados.
- [ ] Credenciais de teste disponíveis em keyring/Vault.
- [ ] MFA/captcha/certificado identificados; plano manual definido.

### Descoberta

- [ ] `tools/discover_portal.py` executado com login manual.
- [ ] URL final, frames, chamadas de rede, screenshot, HTML e trace capturados.
- [ ] Endpoints e payloads documentados em `docs/adapters/<slug>.md` sem credenciais.
- [ ] Estratégia escolhida: API oficial > XHR/JSON > DOM > receita.

### Implementação

- [ ] `manifest.yaml` com `slug`, `name`, `version`, `status: discovery`, `requires_session` correto.
- [ ] `plugin.py` com `create_adapter(manifest, context)`.
- [ ] `adapter.py` ou `recipe.yaml` com snapshot completo.
- [ ] Seletores semânticos com fallback; sem posição fixa.
- [ ] Normalização para `RawInstallment` com `kind` correto.
- [ ] Validação de schema e de negócio.
- [ ] Erros explícitos: sessão, layout, dados inválidos, contagem divergente.

### Testes

- [ ] Fixtures anonimizadas.
- [ ] Teste de contrato do plugin.
- [ ] Teste de contagem de linhas contra o contador do portal.
- [ ] Teste de mutação de HTML (se DOM).
- [ ] Teste de falha de sessão e de layout.
- [ ] `uv run pytest -q`, `ruff check .` e `ruff format --check .` verdes.

### Operação

- [ ] Modo sombra de 3 dias úteis com 100% de correspondência.
- [ ] Divergências documentadas.
- [ ] Manifest promovido para `ready`.
- [ ] Seguradora ativa no seed/scheduler.
- [ ] `/health` e painel mostram a plataforma.
- [ ] Evidência e retenção configuradas.
- [ ] Runbook e responsável por incidentes definidos.

---

## 13. Definição de pronto (geral)

- [ ] `uv run pytest -q` passa.
- [ ] `uv run ruff check .` e `uv run ruff format --check .` passam.
- [ ] Caminho de erro testado (sessão, layout, dados inválidos, parcial).
- [ ] Nenhum segredo ou PII no diff.
- [ ] Documentação atualizada (`docs/adapters/<slug>.md`, README, AGENTS/PLANO quando aplicável).
- [ ] Modo sombra concluído e registrado.
- [ ] Manifest `ready` e scheduler coletando apenas plugins `ready` + seguradoras ativas.
- [ ] Retenção de evidências ativa.
- [ ] Nenhuma ação financeira ou de escrita no portal.

---

## 14. Decisões pendentes

1. **Ordem após a Allianz:** Porto (recomendado pelo PLANO) ou outra seguradora da carteira?
2. **SulAmérica:** está no escopo real ou era apenas cenário de UX?
3. **API Bradesco:** há previsão de liberação das credenciais? O HTML continua sendo o caminho oficial até lá?
4. **Parcelas em Atraso:** ligar `BRADESCO_COLLECT_PARCELAS` depois da sombra ou manter desligado?
5. **Hospedagem:** IP fixo, datacenter ou máquina local da corretora?
6. **Autenticação:** login próprio, SSO ou acesso restrito por rede/loopback na primeira versão?
7. **Canal de alerta:** painel, e-mail, Telegram ou digest diário?
8. **Retenção:** confirmar 90 dias para evidências e definir descarte de screenshots de sessão.
9. **Receita declarativa:** implementar antes da Allianz ou apenas se a descoberta indicar DOM?
10. **ERP/CRM:** qual sistema, qual interface e quem é o responsável?
11. **Termos de uso:** quem valida juridicamente cada portal e com qual frequência?
12. **Capacidade operacional:** quem faz a conferência manual durante os 3 dias de sombra de cada plataforma?

---

## 15. Fora de escopo

- Pagar, emitir boleto, cancelar apólice ou qualquer ação financeira.
- Burlar captcha, MFA, certificado ou mecanismo anti-bot.
- Contornar termos de uso dos portais.
- Notificar clientes por WhatsApp, e-mail ou SMS nesta versão.
- Operação multi-corretora (o produto é single-tenant).
- Integração bidirecional com ERP/CRM no MVP.
- Aplicativo mobile.
- LLM como caminho principal de extração.
- Coleta de sinistros, renovações e documentos nesta fase.
