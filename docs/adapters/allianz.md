# Allianz — descoberta do portal

> **Status:** descoberta de **Parcelas Inadimplentes** concluída, plugin
> implementado e **validado tecnicamente** em 2026-12-10. Promovido para
> `status: ready` em 2026-12-19 após coleta real `SUCCESS` (5 itens, 4 novos,
> janela com 2 ramos); sombra monitorada em andamento.
>
> **Escopo:** parcelas em atraso (`PARCELA`), somente leitura. Propostas
> pendentes ficam fora desta etapa.
>
> **Acesso:** confirmado pelo contratante. Os termos de uso e a autorização
> para automação ainda devem ser validados antes de habilitar a coleta
> automática em produção.

## Portal

- URL inicial: `https://www.allianznet.com.br/ngx-azb-epac/public/home`
- A camada nova é uma SPA **ePac**; o conteúdo operacional roda no app legado
  `drbl13`, dentro do iframe `appArea`.
- Login manual com usuário/senha. Na sessão de 2026-12-10 **não** apareceu
  captcha; MFA/certificado ainda não foi validado.
- Sessão: cookies `JSESSIONID` por caminho (`/drbl13`, `/drwd00`, `/idp`).
  O `storage_state` do Playwright funciona para reutilizar a sessão.
- A tela alvo fica em **Parcelas Inadimplentes**, acessível pelo menu do Auto.
- A tela tem duas visões:
  - **Resultado - Totais**: uma linha por `Cia/Ramo`, com `Ramo BR`,
    `Qtd.Apólices`, `Qtd.Pcs.`, `Prêmio` e `Comissão`.
  - **Resultado - Por Parcela**: o detalhe, com `Recibo`, `Parc.`,
    `Apólice Susep`, `N° Adesão`, `Endosso`, `Dt.Fim Cobert.`,
    `Dt.Prev.Canc.`, `Vcto.`, `Prêmio` e `Comissão`.
- O botão **Voltar** retorna aos totais. **Pesquisar** com o ramo vazio lista
  todos os ramos que têm dados.
- O botão **Gerar Planilha** exporta um CSV.
- No portfólio validado em 2026-12-10, os totais tinham **1 ramo**
  (`1211 - Automóvel`), **3 apólices** e **3 parcelas**; a soma do CSV confere
  com os totais da tela.

## Entrada no legado exige handshake de checksum

O app `drbl13` **não aceita deep link** direto depois de um login novo. A SPA
nova faz um handshake antes de abrir o legado:

```text
GET  /rws-bff-azb-epac/api/private/checksum?url=<url-do-app>
POST /drbl13/SEAServlet?...&checksum=...&timestamp=...&uid=...&token=...
GET  /idp/ (SSO)
GET  /drbl13/main/control.do?...
```

O caminho de menu da SPA é **Gestão → Financeiro → Gestão de Parcelas**
(`GESTION_PARCELAS_04_BR`). Depois do handshake, a tela legada
**Parcelas Inadimplentes** carrega no iframe `appArea`, já na visão
**Resultado - Totais**.

Sem esse handshake, o webdesk responde:

```text
/drwd00/SEATemplates/errServlet.jsp?err=error.checksum.validation
"Erro de validação de dados"
```

Regra: **nunca** abrir `/drbl13/avencer/control.do` ou
`/drbl13/main/control.do` por `goto` direto. O `state.json` só é válido para
coleta quando foi salvo depois que a tabela legada apareceu; um estado salvo
apenas após o login da SPA não tem os `JSESSIONID` de `/drbl13` e `/drwd00` e
será rejeitado pelo checksum.

## Fonte principal: CSV do `GerarArquivoServlet`

O botão **Gerar Planilha** abre:

```text
GET /drbl13/GerarArquivoServlet
  ?opcao=S2
  &susep=<susep>
  &corretor=<corretor>
  &vctoIni=
  &vctoFim=
  &ramo=<ramo>
  &ramoBR=<ramoBR>
  &tipo=INA
  &company=BRA
```

- Requer a sessão `JSESSIONID` do caminho `/drbl13`.
- `vctoIni`/`vctoFim` vazios significam todo o período em atraso.
- `ramo`/`ramoBR` são obrigatórios: sem eles o servlet devolve corpo vazio.
- A resposta vem como `application/vnd.ms-excel`, com
  `filename=gerarArquivoServlet.csv`, codificação **UTF-8** e delimitador `;`.
- Estrutura do arquivo:
  - 5 linhas de preâmbulo (`TIPO: PARCELAS INADIMPLENTES`, `SUSEP:`,
    `COD.CORRETOR:`, `RAMO:`, linha vazia);
  - 1 linha de cabeçalho;
  - N linhas de dados (uma por parcela).

### Colunas do CSV

```text
RECIBO;RAMO;RAMO_BR;MODALIDADE;VENCIMENTO;APOLICE;PARCELA;TOT_PARCELAS;
POL_SUSEP;NR_ADESAO;ENDO_SUSEP;PREMIO_TOTAL;COMISSAO;CD_FILIAL;DS_FILIAL;
CD_CORRETOR;DS_CORRETOR;CPF_CNPJ;SEGURADO;DT_PREV_CANC
```

Campos `POL_SUSEP` e `ENDO_SUSEP` vêm no formato de proteção do Excel
(`="..."`); o parser deve remover esse invólucro antes de usar o valor.

## Mapa para `RawInstallment`

| CSV | Destino |
|---|---|
| `RECIBO` | `external_id` (identificador único da parcela) |
| `RAMO` + `RAMO_BR` | `branch` / composição da chave |
| `MODALIDADE` | `payment_method` — `CCR` = Boleto, `DEB` = Débito em Conta |
| `VENCIMENTO` | `due_date` (`dd/mm/yyyy`) |
| `APOLICE` | código interno da apólice; usar em `external_id` para rastreio |
| `PARCELA` | `installment_number` (`int`) |
| `TOT_PARCELAS` | total de parcelas; preservar em `external_id`/alerta |
| `POL_SUSEP` | `policy_number` (apólice exibida na tela) |
| `NR_ADESAO` | adesão; preservar em `external_id` |
| `ENDO_SUSEP` | endosso; incluir na chave |
| `PREMIO_TOTAL` | `amount_cents` (valor devido da parcela) |
| `COMISSAO` | disponível; não é persistida no MVP |
| `CD_FILIAL` / `DS_FILIAL` | disponível; não é persistido no MVP |
| `CD_CORRETOR` / `DS_CORRETOR` | `producer` (preferir `DS_CORRETOR`) |
| `CPF_CNPJ` | **não persistir**; PII |
| `SEGURADO` | `insured_name` (PII; mascarar na UI quando necessário) |
| `DT_PREV_CANC` | `deadline` (data limite / previsão de cancelamento) |

Chave de deduplicação proposta, alinhada ao critério do Bradesco
(`Cia/Ramo/Apólice/Item/Endosso/Prest./Vencimento`):

```text
policy_number = f"{RAMO}-{POL_SUSEP}/{NR_ADESAO}/{ENDO_SUSEP}"
installment_number = int(PARCELA)
due_date = VENCIMENTO
kind = PARCELA
```

O `external_id` pode ser:

```text
f"{RECIBO}|{NR_ADESAO}|{PARCELA}/{TOT_PARCELAS}"
```

Observações:

- `APOLICE` é um código interno numérico; `POL_SUSEP` é a apólice exibida na
  tela. A chave usa `POL_SUSEP`.
- `PREMIO_TOTAL` é o valor devido da parcela; confirmar com o contratante se
  há desconto/juros que mudem o valor efetivo.
- `DT_PREV_CANC` alimenta `deadline`; a UI já exibe `DATA LIMITE`.
- Não há boleto (URL/código) no CSV. O campo fica vazio no MVP.
- O CSV não tem nome do ramo; o `branch` pode usar o código (`1211`) ou o
  mapa de rótulos da tela (`1211 - Automóvel`). O adapter deve preferir o
  rótulo quando disponível.

## Estratégia

Prioridade do `AGENTS.md`: API oficial > endpoints internos > DOM.

1. **API oficial:** não foi identificada nesta descoberta.
2. **Endpoint interno (escolhido):** CSV do `GerarArquivoServlet`, que é
   estável, traz os campos necessários e permite conferir a soma com os totais
   da tela.
3. **Fallback:** parsear a tabela HTML de `Resultado - Por Parcela` se o CSV
   falhar ou mudar. O fallback deve falhar de forma explícita, nunca devolver
   lista vazia.

A coleta deve:

1. abrir o portal com o `state.json`;
2. chegar à visão **Resultado - Totais** e ler os pares `Ramo`/`Ramo BR`;
3. para cada par, buscar o CSV com `ramo`/`ramoBR`;
4. validar o cabeçalho, a quantidade de linhas e a soma de `PREMIO_TOTAL` com
   os totais da tela;
5. normalizar para `RawInstallment` e retornar o snapshot completo.

Se um ramo falhar, a execução deve ser `PARTIAL` (ou `FAILED` se nenhum ramo
concluir), sem regularizar os ramos não verificados. O contrato
`completed_windows` deve ser usado apenas se houver uma janela de datas
efetivamente consultada; nesta tela a consulta é “todas as inadimplências”,
sem janela.

## Sessão e renovação

- O `state.json` do Playwright é suficiente para reutilizar a sessão **desde
  que tenha sido capturado com a tela legada aberta** (cookies `JSESSIONID`
  de `/drbl13` e `/drwd00`). Ele não deve ser gerado apenas após o login da SPA.
- **Login automático:** `tools/auto_login_allianz.py` usa
  `ALLIANZ_LOGIN`/`ALLIANZ_LOGIN_PASSWORD` (env) ou o keyring. A tela tem
  `input[name='username']`, `input[name='password']` e **Iniciar sessão**.
  Depois do login, o worker obtém o checksum no BFF da própria SPA
  (`/api/private/checksum`) e replica o formulário `SEAServlet` no iframe
  `appArea`, usando o token e o `agente7` da sessão; em seguida abre
  `Parcelas Inadimplentes` e só então salva o `state.json`. O caminho manual
  equivalente é **Gestão → Financeiro → Gestão de Parcelas**. Com
  `ALLIANZ_AUTO_LOGIN_MANUAL_FALLBACK_S>0`, mantém o navegador visível aberto
  para conclusão manual; sem o fallback, falha com instrução explícita se o
  handshake não puder ser usado.
- **Renovação manual:** o botão **Renovar manualmente** em `/sessions` usa
  `tools/renew_allianz.py`, que não exige credenciais no `.env`: o operador faz
  o login no navegador e o worker tenta o mesmo handshake de checksum
  automaticamente. Se precisar, o operador pode abrir
  **Gestão → Financeiro → Gestão de Parcelas** manualmente; o worker nunca faz
  deep link e espera `table#tableResult` no iframe.
- **Sem estado parcial:** o `state.json` só é salvo depois que a tela legada
  carrega. Se a janela fechar antes, nenhum estado é publicado; a conexão
  continua “expirada” e o operador refaz o login.
- Para gerar a sessão pela descoberta assistida, o comando antigo continua
  válido:

```bash
uv run python tools/discover_portal.py \
  --slug allianz \
  --url "https://www.allianznet.com.br/ngx-azb-epac/public/home" \
  --channel chrome
cp data/discovery/allianz/<timestamp>/state.json data/sessions/allianz.json
```

  Faça o login e abra **Gestão → Financeiro → Gestão de Parcelas**; espere a
  tela legada **Parcelas Inadimplentes** (visão de totais) carregar e pressione
  ENTER. O `state.json` gerado contém os `JSESSIONID` de `/drbl13` e `/drwd00`.
- O arquivo de sessão contém `JSESSIONID` e **nunca** deve ser commitado,
  copiado para docs ou logado.
- A coleta automática deve levantar `AdapterSessionExpired` quando a resposta
  for login/403/redirect para a tela de acesso.

## Segurança e LGPD

- O CSV contém nome, CPF/CNPJ, apólice, filial e corretor. O domínio não
  persiste CPF; `CPF_CNPJ` deve ser ignorado.
- Não logar o CSV bruto nem payloads com PII.
- Evidências e capturas de descoberta seguem a retenção configurada
  (`EVIDENCE_RETENTION_DAYS`, padrão 90 dias; capturas de descoberta: 30 dias).
- A URL do servlet contém códigos do corretor; tratar como configuração
  sensível, não como constante de código/documento.
- O acesso é somente leitura; nenhum clique em pagar, emitir ou cancelar.

## Riscos e perguntas abertas

- **Termos de uso:** validar a autorização de automação somente leitura antes
  de produção (ALL-01).
- **Sessão curta:** o `JSESSIONID` expira; sem renovação automática, a coleta
  diária pode exigir intervenção.
- **App legado:** `drbl13` é stateful, usa tokens de formulário
  (`com.ats.webbeans.struts.*`) e exige o handshake de checksum da SPA a cada
  login novo; deep link direto recebe `error.checksum.validation`.
- **`ramoBR`:** cada ramo pode ter um código diferente; ele vem da visão de
  totais. O adapter deve sempre ler os totais, nunca assumir `31`.
- **`PREMIO_TOTAL`:** confirmar se é o valor efetivamente devido (juros,
  descontos e correção).
- **`CCR`:** o rótulo “Boleto” foi confirmado visualmente; validar o
  dicionário completo de modalidades.
- **Outros ramos:** o portfólio de 2026-12-10 tinha só `1211`; a tela de
  totais com ramo vazio lista todos os ramos com dados. O adapter deve iterar
  a lista retornada, não fixar um ramo.
- **Propostas:** fora do escopo desta etapa.

## Validação real (2026-12-10)

- Login manual; sem captcha detectado.
- Tela **Parcelas Inadimplentes** com **3 apólices / 3 parcelas** no ramo
  `1211 - Automóvel`.
- Visão de totais: 1 ramo, 3 apólices, 3 parcelas; soma de `PREMIO_TOTAL` do
  CSV confere com o total da tela.
- CSV: 3 linhas de dados, 3 `RECIBO` distintos, 3 `POL_SUSEP` distintos.
- `VENCIMENTO`, `PREMIO_TOTAL` e `DT_PREV_CANC` conferem com a tabela HTML.
- Export com `ramo`/`ramoBR` explícitos: HTTP 200, CSV de 3 linhas.
- Export sem `ramo`/`ramoBR`: corpo vazio; a iteração por ramo é obrigatória.
- Totais com `ramo` vazio: retornou apenas `1211`; não havia outros ramos com
  inadimplência no portfólio nessa data.
- Captura e trace locais em `data/discovery/allianz/20261210T123300Z/`
  (contêm PII/sessão; **não commitar**; expurgar após a sombra/promoção).

### Validação do plugin (2026-12-10)

- `AllianzAdapter.fetch_pending_report()` real, via Playwright: `SUCCESS`,
  **3 itens**, `completed_kinds = {PARCELA}`, sem erros, 3 apólices distintas,
  1 ramo (`1211 - Automóvel`), valores positivos e 3 prazos preenchidos.
- `uv run python -m corretor.cli collect allianz`: `SUCCESS`, 3 itens,
  **3 novas**.
- Repetição imediata: `SUCCESS`, 3 itens, **0 novas/0 resolvidas**
  (idempotente).
- Painel: **7 pendências abertas** (3 Allianz + 4 Bradesco).
- A coleta não alterou o Bradesco e não houve erro de sessão.

## Implementação (2026-12-10)

- `src/corretor/plugins/allianz/manifest.yaml`: `status: ready` (promovido em
  2026-12-19), `requires_session: true`.
- `plugin.py`: `create_adapter()` devolve o `AllianzAdapter`.
- `adapter.py`: abre a tela legada com o `state.json`, lê a visão de totais,
  busca o CSV de cada par `Ramo`/`Ramo BR` e valida quantidade e soma contra
  os totais. Falha de qualquer ramo levanta `AdapterError` (não há coleta
  parcial de um único tipo).
- `csv_export.py`: parser puro do CSV, com `="..."`, datas `dd/mm/yyyy`,
  valores pt-BR e validação de cabeçalho/colunas.
- Settings: `ALLIANZ_STATE_PATH`, `ALLIANZ_LEGACY_URL`, `ALLIANZ_EXPORT_URL`,
  `ALLIANZ_HEADLESS`, `ALLIANZ_TIMEOUT_MS`, `ALLIANZ_MAX_PAGES`.
- Testes: fixture CSV anonimizada, parser, totais por cabeçalho, URL de
  export, sessão expirada, CSV inválido e configuração. Suite verde e
  `ruff` limpo.
- O auto-login e a renovação manual estão implementados; a validação real do
  auto-login depende das credenciais da Allianz no `.env` local ou keyring.
- **Validação real concluída em 2026-12-10:** o adapter retornou 3 itens e a
  coleta no banco foi idempotente.

### Correção do checksum (2026-12-13)

- `tools/renew_allianz.py` e `tools/auto_login_allianz.py` não fazem mais
  `goto` direto para o legado. A renovação obtém o checksum da SPA, replica o
  formulário `SEAServlet` e abre `Parcelas Inadimplentes`; se o handshake
  falhar, o operador pode abrir **Gestão → Financeiro → Gestão de Parcelas**
  manualmente (ou o auto-login cai no fallback manual, quando configurado).
- O worker detecta `errServlet.jsp?err=error.checksum.validation` e orienta o
  menu em vez de repetir o deep link.
- Quando o menu não está acessível, o worker replica o formulário da SPA:
  obtém o checksum no BFF com o token da sessão e envia `SEAServlet` no iframe
  `appArea`. O checksum é sempre emitido pelo portal; nada é forjado.
- O `state.json` só é salvo depois de `table#tableResult` aparecer; não há
  mais estado parcial com login ainda não validado.
- O adapter diferencia sessão expirada de erro de checksum e orienta a
  reconexão pelo menu.
- Testes: `tests/infrastructure/test_allianz_login.py`, testes do manager e do
  adapter cobrem a detecção do erro e a orientação do menu.

## Próximos passos

1. ~~Implementar o plugin `allianz` com `status: discovery`.~~ Concluído.
2. ~~Configurar sessão e URLs por ambiente.~~ Concluído.
3. ~~Parser CSV + fixture + testes.~~ Concluído.
4. ~~Coleta real com sessão nova; `SUCCESS`, 3 itens e idempotência.~~
   Concluído em 2026-12-10.
5. Pendente: validar o auto-login real com `ALLIANZ_LOGIN`/
   `ALLIANZ_LOGIN_PASSWORD` e confirmar que o `state.json` salvo coleta.
6. Em andamento: sombra de 3 dias úteis, comparando com os totais da tela;
   manifest promovido para `ready` em 2026-12-19 para habilitar o agendador.
7. Pendente: expurgar a captura `data/discovery/allianz/20261210T123300Z/`
   após a sombra/promoção (contém PII/sessão).
