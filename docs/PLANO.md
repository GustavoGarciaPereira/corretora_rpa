# Plano de Execução — Corretor RPA

> **Status em 2026-12-06:** etapa 0 concluída; etapa 1 em andamento. O Bradesco
> já tem adapter da **API oficial** de Propostas Pendentes (OAuth2/JWT), fallback
> HTML com sessão assistida e renovação/login automático. A fonte principal de
> **Parcelas em Atraso** passou a ser a **Consulta Expressa → Prestações
> Pendentes**, consolidada e com janela de 90 dias; as Propostas ficam
> desativadas por padrão. O adapter consolidado está implementado e coberto por
> testes, mas a validação real ainda depende de uma sessão nova. O manifest
> segue `discovery` e o onboarding comercial da API está em **standby**. O
> painel cobre workflow, planilha/CSV, scheduler e `/health`. A Etapa 1 já
> implementou coleta automática filtrada por manifest, dias úteis, `PARTIAL`
> por fonte, retenção de evidências e proteção do `/sessions`; falta o modo
> sombra e a promoção do plugin.
>
> **Próximo marco:** concluir o **Bradesco em produção assistida** (3 dias úteis
> de sombra) e promover o manifest para `ready` antes de ampliar a cobertura.
> Adicionar a Allianz agora aumentaria a superfície de falha sem antes provar a
> operação diária do único portal real.
>
> **Decisão de 2026-12-10:** a **descoberta somente leitura** da Allianz foi
> antecipada a pedido do contratante para reduzir o risco de acesso e mapear a
> fonte. O plugin foi implementado e validado tecnicamente no mesmo dia; ele
> não entra em produção antes de a sombra da Allianz e a do Bradesco fecharem.
> O Bradesco continua em `discovery` e a sombra será retomada.

## Princípios

- Entregas **verticais**: cada etapa termina com algo funcionando de ponta a
  ponta (coleta → banco → painel), não apenas camadas isoladas.
- **Uma seguradora estável em produção antes de iniciar a próxima.**
- **Segurança e LGPD antes de expor o painel** para a equipe ou para a rede.
- Falha de coleta **nunca** vira lista vazia; resultados parciais são visíveis.
- Toda etapa termina com **demo + testes + documentação**.
- Nenhuma credencial real entra no repositório, em chats ou em logs.
- Até a validação de cada portal, o desenvolvimento usa **dados demo fictícios**.
- Primeiro em **modo sombra** (coleta real comparada ao processo manual), depois
  em produção assistida.

## Visão das etapas

| Etapa | Entrega | Estimativa | Estado |
|---|---|---|---|
| 0 | Fundação: Clean Architecture + plugins + adapter demo + painel + testes | 1–2 dias | **Concluída** |
| 1 | Bradesco em produção assistida: sombra, promoção, dias úteis, `PARTIAL`, retenção e proteção do `/sessions` | 3–5 dias | **Em andamento** |
| 2 | Operação diária e segurança: autenticação/papéis, watchdog com alerta, digest e workflow auditável | 1–1,5 semana | Pendente |
| 3 | Cobertura e resiliência: Allianz, receita declarativa, testes de mutação e Porto | 2–3 semanas | **Em andamento (Allianz validada; sombra pendente)** |
| 4 | Infraestrutura e deploy: Alembic/Postgres/Docker, backup, métricas e runbook | 1 semana | Pendente |
| 5 | Integração com ERP/CRM via API/webhook idempotente | 1 semana | Pendente |

> Estimativas para 1 desenvolvedor. Não incluem tempo de liberação de acesso,
> negociação com seguradoras, validação jurídica dos termos de uso ou onboarding
> comercial da API.

---

## Etapa 0 — Fundação (concluída)

**Objetivo:** plataforma rodando localmente com dados fictícios e o caminho
completo de coleta, sem depender de portal real.

### Entregue

- Domínio, aplicação, infraestrutura e interfaces separados por Clean
  Architecture; composition root em `container.py`.
- SQLAlchemy 2.0 + SQLite, store transacional, evidência JSON por execução.
- Loader de plugins com validação de manifest e isolamento de plugin quebrado.
- Plugin demo com dados fictícios e `_template/` para novos adapters.
- Painel FastAPI + Jinja/HTMX: cards, filtros, tabela, detalhe, histórico de
  eventos, atualização inline de status, `/planilha` e exportação CSV.
- CLI: `init-db`, `seed`, `collect`, `mark-overdue`, `plugins`, `scheduler`,
  `credentials`.
- Coleta idempotente; falha preserva os dados anteriores e marca a execução
  como `FAILED`, sem esvaziar o painel.
- `/plugins`, `/runs`, `/health` (alias `/healthz`) e testes verdes.

### Critérios de aceite atendidos

- `uv run pytest -q` e `uv run ruff check .` passam.
- `uv run python -m corretor.cli seed` popula o painel com dados fictícios.
- `uvicorn corretor.main:app` exibe o painel funcionando.
- Coleta manual é idempotente.
- Simular falha do adapter mantém os dados anteriores.
- `/plugins` mostra o plugin demo e eventuais erros de carregamento.

---

## Etapa 1 — Bradesco em produção assistida (3–5 dias) — EM ANDAMENTO

**Objetivo:** provar que o único portal real funciona diariamente em modo sombra
e promover o plugin com segurança, sem ampliar a cobertura.

> **Implementado em 2026-12-01:** coleta automática só para plugins `ready` e
> seguradoras ativas; coleta manual de `discovery` com aviso; dias úteis
> (`SCHEDULER_DAYS=mon-fri`); `PARTIAL` por fonte sem regularizar o tipo não
> verificado; retenção de evidências (`EVIDENCE_RETENTION_DAYS=90`) e expurgo no
> job diário/CLI; `/sessions` restrito ao loopback; testes de `mark_overdue`,
> `run_daily_job`, filtro por manifest, `PARTIAL` e sessão expirada.
>
> **Validação real em 2026-12-01:** coleta de Propostas via Playwright OK;
> Propostas + Parcelas OK em banco temporário; reexecução idempotente; coleta só
> de Propostas preservou a `PARCELA`; falha simulada de Parcelas gerou `PARTIAL`
> sem regularizar o tipo não verificado.
>
> **Descoberta e implementação em 2026-12-06:** a fonte principal passou a ser a
> **Consulta Expressa → Prestações Pendentes** (`/INET-ConsultaExpressa`), com
> janela de 90 dias, paginação e parser por cabeçalho. O diff ganhou
> `completed_windows` para não regularizar parcela fora do período consultado;
> Propostas ficam desativadas por padrão. Coleta real com sessão nova deu
> `SUCCESS`, 4 itens; a segunda execução deu 0 novos/0 resolvidos. O modal de
> expiração de senha e a paginação em “PRÓXIMA PÁGINA” foram tratados.
>
> **Dia 1 da sombra em 2026-12-07:** coleta pelo botão `/plugins` com sessão
> aberta deu `SUCCESS`, 4 itens, 0 novos/0 resolvidos; os 4 registros se
> distribuem em `186/515` (1), `244/927` (2) e `244/990` (1) e os cards por ramo
> confirmaram o total. Falta cumprir 2026-12-08 e 2026-12-09.
>
> **Pendente:** dias 08–09/12 da sombra, promoção do manifest para `ready`,
> validação operacional do HTML/API e evidência com screenshot/trace quando o
> navegador estiver disponível.

### 1.1 Modo sombra (3 dias úteis)

- Comparar diariamente o resultado automático com a conferência manual no
  portal.
- Registrar divergências, tempo economizado e falhas em
  `docs/adapters/bradesco-consulta-expressa.md`, **sem credenciais**.
- Só promover quando **100% das pendências encontradas manualmente** aparecerem
  no painel por **3 dias úteis consecutivos**.
- **Em andamento (1/3 confirmado):** 2026-12-07, `SUCCESS`, 4 itens,
  0 novos/0 resolvidos; cards por ramo confirmados pelo operador. Próximos dias
  úteis: 08 e 09/12.

### 1.2 Promoção controlada do plugin

- Promover o manifest de `discovery` para `ready` após o modo sombra.
  **Pendente (sombra 1/3 em 07/12).**
- A coleta (scheduler, CLI e web) respeita o status do manifest: a rotina
  automática considera apenas `ready`; a coleta manual de `discovery` é
  permitida com aviso; `disabled` é bloqueado. **Implementado.**
- Comportamento de `seed` e do scheduler para plugins `discovery`/`disabled`
  explícito e testado. **Implementado.**
- Documentar a decisão no guia do adapter. **Pendente após a sombra.**

### 1.3 Confiabilidade da coleta

- **Dias úteis:** coleta de segunda a sexta (`SCHEDULER_DAYS=mon-fri`) no
  scheduler web e no CLI. **Implementado.**
- **`PARTIAL`:** quando uma fonte da mesma seguradora conclui e outra falha
  (ex.: Propostas OK e Parcelas em Atraso com erro), o adapter relata
  `completed_kinds` e o diff só regulariza os tipos concluídos. Um adapter que
  não consegue ler nenhuma fonte continua obrigado a levantar `AdapterError`;
  nunca retornar lista incompleta como sucesso. **Implementado.**
- **Evidência de falha:** JSON de erro e de `PARTIAL` já são salvos. Screenshot
  ou trace no fallback HTML quando o navegador estiver disponível. **Parcial.**
- **Testes:** `mark_overdue`/`VENCIDA`, `run_daily_job`, filtro por status do
  manifest, `PARTIAL` e sessão expirada. **Implementado.**

### 1.4 Segurança mínima e LGPD

- `/sessions` protegido por loopback (`SESSION_RENEWAL_LOCAL_ONLY=true`) e
  rotas de renovação com `403` fora dele. **Implementado**; autenticação
  definitiva fica na Etapa 2.
- **Retenção de evidências:** `EVIDENCE_RETENTION_DAYS` (padrão **90 dias**),
  expurgo no job diário e no comando `purge-evidence`, com teste.
  **Implementado.**
- Revisão inicial de PII: o domínio não persiste CPF; logs não registram payload
  bruto; evidências seguem a retenção. Revisão formal de LGPD e mascaramento de
  outros dados continuam pendentes.
- README corrigido para refletir a retenção e a ausência de CPF no domínio.
  **Implementado.**

### Critérios de aceite da Etapa 1

- Coleta real em modo sombra por 3 dias úteis consecutivos, sem intervenção
  diária, com 100% de correspondência com a conferência manual.
- Plugin promovido a `ready` e scheduler coletando apenas plugins `ready` e
  seguradoras ativas.
- Falha de portal/layout gera `FAILED` ou `PARTIAL` com evidência, sem falso
  “sem pendências”.
- `/sessions` inacessível sem autenticação ou fora do loopback.
- Retenção de evidências configurada, testada e documentada.
- `pytest`, `ruff check` e `ruff format --check` passam; docs atualizados.

---

## Etapa 2 — Operação diária e segurança (1–1,5 semana)

**Objetivo:** transformar a coleta em rotina confiável, utilizável pela equipe e
com acesso controlado.

### Passos

- **Autenticação e papéis:** operador e gestor veem toda a carteira; produtor vê
  apenas seus clientes. Toda alteração registra o autor.
- **Watchdog com alerta:** notificar falha, `PARTIAL` ou seguradora sem sucesso
  há mais de `STALE_AFTER_HOURS` (padrão 26h). Canal interno a definir (e-mail,
  Telegram ou digest no painel).
- **Digest interno diário** para a operação, sem notificar clientes.
- **Workflow auditável:** validar transições, exigir justificativa para
  `DESCARTADA`, registrar diff dos campos alterados e autor do evento.
- **Estados de tela:** atualizado, atualizando, parcial, desatualizado e vazio;
  banner por seguradora com motivo, último sucesso e ação de tentar novamente.
- **Filtros:** incluir produtor, manter filtros salvos e exibir a próxima
  execução prevista.
- **Testes:** autenticação/papéis, watchdog, transições e estados de tela.

### Critérios de aceite da Etapa 2

- Operador consegue tratar uma pendência do início ao fim sem planilha.
- Produtor vê somente as pendências dos seus clientes.
- Toda falha é detectada e visível no mesmo dia, com alerta interno.
- Toda alteração é auditável com autor, data e valores anteriores/novos.
- Uma semana em produção assistida com zero parcelas perdidas.

---

## Etapa 3 — Cobertura e resiliência (2–3 semanas)

**Objetivo:** cobrir as demais seguradoras e aumentar a resistência a mudanças
de layout sem aumentar o risco operacional.

### Passos

- **Allianz** (primeira da etapa): descoberta documentada em
  `docs/adapters/allianz.md` em 2026-12-10 (login manual, Network/DevTools,
  tela de Parcelas Inadimplentes e CSV do `GerarArquivoServlet`). Plugin
  implementado como `discovery`, com parser CSV, iteração por `Ramo/Ramo BR` e
  testes; validação real em 2026-12-10 deu `SUCCESS` com 3 itens e idempotência.
  Falta a sombra de 3 dias úteis; MFA/captcha e termos de uso ainda a validar.
- Estratégia de coleta, nesta ordem: **API oficial > endpoint interno (XHR/JSON)
  > DOM com Playwright**.
- **Receita declarativa** (`mode: recipe`): loader, `recipe.yaml` versionado por
  seguradora, seletores semânticos com fallback por campo e validação de schema.
- **Testes de mutação de HTML** para todos os adapters DOM: classes, ordem de
  colunas, wrappers e labels.
- **Saúde por seguradora e métricas** de coleta (última execução, último
  sucesso, duração, itens e falhas).
- **Porto** depois da Allianz estável, um portal por vez.
- Retomar o onboarding da API Bradesco quando o acesso comercial for liberado,
  em paralelo e sem bloquear a operação HTML.
- **Fallback com LLM** apenas depois de receita e testes de mutação; nunca como
  caminho principal, sempre com PII mascarada, saída estruturada e aprovação
  humana.

### Critérios de aceite da Etapa 3

- Três seguradoras coletando diariamente.
- Mudança simples de layout corrigida por configuração, sem deploy de código.
- Tempo médio de detecção de falha menor que uma execução e correção em até um
  dia útil.
- Todo adapter DOM coberto por testes de mutação.

---

## Etapa 4 — Infraestrutura e deploy (1 semana)

**Objetivo:** operar com banco de produção, backup e monitoramento confiáveis.

### Passos

- Introduzir **Alembic** antes da migração; substituir `create_all` por
  migrações versionadas.
- **PostgreSQL + Docker Compose**, com backup e restauração testada.
- Deploy com **IP fixo**, HTTPS, segredos em cofre e `/sessions` sem exposição
  pública.
- Logs estruturados, Sentry/métricas, healthchecks e alerta de coleta parada.
- Rotina de retenção/LGPD: prazo de evidências, mapa de dados pessoais, revisão
  de acessos e descarte seguro.
- **Runbook operacional:** o que fazer quando um portal falha ou uma sessão
  expira.

### Critérios de aceite da Etapa 4

- Backup e restauração validados.
- Nenhum segredo ou PII em logs, imagens ou repositório.
- Health check e monitoramento ativos, com alerta de coleta parada.
- Operação consegue resolver incidentes com o runbook.

---

## Etapa 5 — Integração com ERP/CRM (1 semana)

**Objetivo:** levar os dados para o sistema da corretora com segurança e sem
duplicidade.

### Passos

- API de leitura + webhook/outbox idempotente para o ERP/CRM.
- Autenticação de API, papéis e trilha de auditoria.
- Retry com idempotência; falha de integração não perde evento.
- Monitoramento e runbook específicos da integração.

### Critérios de aceite da Etapa 5

- Dados chegam ao sistema destino sem duplicidade.
- Falha de integração não perde evento (retry + outbox).
- Operação consegue reprocessar e auditar a integração.

---

## Decisões e dependências

| Momento | Decisão/ação necessária |
|---|---|
| Antes da Etapa 1 | Confirmar o **Bradesco** como primeiro portal em produção assistida |
| Antes da Etapa 1 | Confirmar janela de modo sombra (3 dias úteis) e retenção de evidências (padrão 90 dias) |
| Etapa 1 | Confirmar acesso à API oficial ou manter o fallback HTML durante o standby comercial |
| Etapa 2 | Definir quem usa o painel, papéis, destinatários do digest e horário da coleta |
| Etapa 2 | Confirmar onde hospedar; autenticação é pré-requisito para acesso da equipe |
| Etapa 3 | Liberar acesso/teste da Allianz e confirmar termos de uso |
| Etapa 3 | Priorizar Porto e indicar contatos/API oficial, se existirem |
| Etapa 4 | Definir destino de backup, política de LGPD e responsável por incidentes |
| Etapa 5 | Informar o sistema destino (ERP/CRM) e a interface de integração |

## Riscos e mitigação

| Risco | Mitigação |
|---|---|
| Layout do portal muda | API/XHR primeiro; receita com fallbacks; testes de mutação; evidência de falha |
| Sessão expira ou exige captcha/MFA | Renovação automática, fallback manual e `NEEDS_ATTENTION`; nunca contornar proteção |
| Coleta falha e parece “sem pendências” | `FAILED`/`PARTIAL` explícitos, dados anteriores preservados e alerta |
| PII em evidências/logs | Retenção, mascaramento, acesso restrito e revisão de logs |
| Plugin `discovery` entra na rotina | Coleta filtra status do manifest e seguradora ativa |
| Escopo cresce antes da base estabilizar | Uma seguradora por vez; critérios de aceite por etapa |

## Ritual de trabalho

1. Implementar uma entrega vertical pequena.
2. Rodar testes e lint.
3. Demonstrar o fluxo funcionando.
4. Atualizar docs (PRD/AGENTS/README) se o escopo ou a arquitetura mudarem.
5. Seguir para a próxima entrega.

## Próximo passo

O código principal da **Etapa 1** está fechado. Falta a validação operacional:

1. Iniciar o modo sombra do Bradesco e registrar divergências por 3 dias úteis.
2. Comparar 100% das pendências manuais com o painel antes de promover.
3. Promover o manifest de `discovery` para `ready`.
4. Avaliar screenshot/trace de falha no fallback HTML e a revisão formal de LGPD.
5. Só então iniciar a Allianz, conforme `docs/BACKLOG-INTEGRACOES.md`.

Nenhuma credencial real é necessária para desenvolver ou testar o código desta
etapa.
