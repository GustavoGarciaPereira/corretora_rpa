# Bradesco — Consulta Expressa / Prestações Pendentes

**Status:** descoberta concluída, adapter implementado e **validado
tecnicamente em 2026-12-06** com sessão nova: `SUCCESS`, 4 itens e segunda
execução idempotente (0 novos/0 resolvidos). Falta comparar o total com os
cards por ramo e cumprir a sombra. Nenhuma alteração foi feita na plataforma
Bradesco.

**Escopo:** fonte consolidada de **parcelas em atraso** (`PARCELA`), somente
leitura, para substituir a coleta ramo a ramo. Não é a tela de **Propostas
Pendentes** (`PROPOSTA`).

## Por que esta fonte

A tela **Consulta Expressa → Outras Consultas → Prestações Pendentes** devolve,
em uma única tabela, as prestações pendentes de pagamento de todas as
companhias/ramos do corretor logado. É o fluxo direto que o contratante está
validando.

- Entrada: `Painel Auto → Serviços → Consulta Expressa`.
- A aplicação legada roda no iframe `bspn-iframe-submit-dp`.
- O filtro padrão é **90 dias** (`filtro.dataInicial` a `filtro.dataFinal`).
- O resultado é HTML; há exportação em **PDF**, não em XLS/CSV.

## Fluxo observado

1. Login manual no portal; a sessão é a mesma usada pelo adapter atual.
2. Abrir `/pnegocios/wps/myportal/portalnegocios/arealogada/auto/servicos/consulta-expressa`.
3. O portal carrega o iframe `bspn-iframe-submit-dp` em
   `/INET-ConsultaExpressa/exibirFiltrosConsulta.do`.
4. Selecionar **Prestações Pendentes** em “Outras Consultas”; o filtro é
   carregado por `GET /INET-ConsultaExpressa/exibirFiltroPrestacoesPendentes.do`.
5. Clicar em **Consultar em tela**; o botão chama
   `submeterOutrasConsultas(...)` e envia
   `POST /INET-ConsultaExpressa/exibirPrestacoesPendentes.do`.
6. O resultado traz a tabela e o botão **Próxima página**, que envia
   `POST /INET-ConsultaExpressa/obterProximaPagina.do`.
7. O link **Clique aqui para baixar impressão em PDF** aponta para
   `gerarPDFPrestacoesPendentes.do`.

## Contrato HTTP observado

Os nomes de campos abaixo são estáveis; os **valores** de sessão, corretor e
tokens não devem ser hardcoded.

### `INFO_COR`

A página do portal expõe um objeto JavaScript `INFO_COR` com os dados da
corretora logada:

| Campo | Uso |
|---|---|
| `cd_cgccpf` | CNPJ do corretor; sensível, obtido da página em runtime |
| `nome` | Nome do corretor; sensível, obtido da página em runtime |
| `id_cia` | Código da companhia para a consulta |
| `ctrl` | Token de sessão/controle da aplicação legada |

O portal ofusca `cd_cgccpf`, `nome` e `id_cia` antes de enviar. A chave e a
função ficam no JS da própria página. **Preferir clicar no botão “Consultar em
tela”** a replicar a ofuscação; assim o portal monta e assina a requisição.

### `POST /INET-ConsultaExpressa/exibirFiltrosConsulta.do`

Formulário `application/x-www-form-urlencoded` observado:

| Campo | Valor observado |
|---|---|
| `isProdutor` | `N` |
| `ctrl` | token de `INFO_COR` |
| `tipoConsulta` | `outrasConsultas` |
| `keepParamsUrl` | `1` |
| `nome` | nome do corretor (ofuscado) |
| `tipo_acesso` | `M` |
| `id_cia` | código da companhia (ofuscado) |
| `cd_cgccpf` | CNPJ do corretor (ofuscado) |

Resposta: HTML da aplicação legada (`text/html`, ~42 KB).

### `GET /INET-ConsultaExpressa/exibirFiltroPrestacoesPendentes.do`

Carrega o filtro. Formulário `id-form-filtro-outras-consultas`:

| Campo | Observação |
|---|---|
| `filtro.dataInicial` | data no formato `DDMMYYYY` |
| `filtro.dataFinal` | data no formato `DDMMYYYY` |
| `controleAba` | `oc` (outras consultas) |
| `controleAction` | `exibirPrestacoesPendentes.do` |
| `corretorSucursal` | `TODOS` para todas as sucursais |

O botão **Consultar em tela** chama
`submeterOutrasConsultas(url, token1, token2, idCia)`; os tokens vêm do próprio
HTML do filtro.

### `POST /INET-ConsultaExpressa/exibirPrestacoesPendentes.do`

Mesmos campos do filtro. Resposta: HTML com a primeira página da tabela.
O cabeçalho da resposta mostra o período consultado, por exemplo:
`Consulta de Prestações pendentes de pagamento entre DD/MM/AAAA a DD/MM/AAAA`.

### `POST /INET-ConsultaExpressa/obterProximaPagina.do`

Paginação:

| Campo | Observação |
|---|---|
| `codigoControleProximaPagina` | começa em `1` e avança a cada página |
| `codigoTipoConsulta` | `5` no fluxo observado |

Repetir enquanto existir o botão **Próxima página**. A última página não traz
o botão.

### Exportação

`gerarPDFPrestacoesPendentes.do` gera o PDF da consulta. Não é necessário para o
MVP; a tabela HTML já entrega os campos.

## Tabela de resultado

Colunas da tabela visível, mapeadas por **texto do cabeçalho** (nunca por
índice):

`Cia`, `Ramo`, `Apólice`, `Item`, `Endosso`, `Segurado`, `Nº Contrato`,
`Telefone E-mail`, `Prest.`, `Valor prêmio.`, `Data venc.`, `Dias pendentes`,
`Histórico da Apólice`.

Há uma **segunda tabela oculta** (`div-id-prestacoes-pendentes`,
`display: none`) com 12 colunas e os mesmos registros, separando `E-mail` e
`Telefone`. Ela deve ser ignorada para não duplicar linhas.

## Observado na sessão de 2026-12-06

- Período padrão: `07/09/2026` a `06/12/2026` (90 dias).
- 2 linhas por página; 2 páginas; **4 registros únicos**, sem duplicidade entre
  as páginas.
- A segunda página não tinha botão **Próxima página**.
- O cabeçalho da consulta mostra a sucursal e o código do corretor. Usar o
  **código** do corretor como `producer`, não o nome.
- A sessão expirou poucos minutos depois; o portal passou a responder
  `Access Gateway` com HTTP 403. O adapter deve detectar isso e sinalizar
  sessão, **nunca** retornar lista vazia.

## Mapa implementado para `RawInstallment`

| Campo do domínio | Origem / regra |
|---|---|
| `policy_number` | `Cia-Ramo/Apólice/Item/Endosso` (item e endosso normalizados como inteiros) |
| `insured_name` | `Segurado` |
| `branch` | `Cia {Cia} / Ramo {Ramo}` (códigos, sem tabela de nomes) |
| `installment_number` | `Prest.` |
| `due_date` | `Data venc.` (`DD/MM/AAAA`) |
| `amount_cents` | `Valor prêmio.` em formato brasileiro (`1.234,56` → `123456`) |
| `producer` | código do corretor no cabeçalho da consulta |
| `external_id` | `Cia\|Ramo\|Apólice\|Item\|Endosso\|Prest.` |
| `boleto_url` | não disponível nesta fonte (melhoria futura) |
| `kind` | `PARCELA` |

A chave de deduplicação inclui **Cia + Ramo + Apólice + Item + Endosso +
Prest. + Data venc.**, então a mesma apólice em companhias/ramos diferentes não
colide.

Pontos de atenção:

- `Cia` e `Ramo` são códigos. O painel exibe `Cia X / Ramo Y`; se o contratante
  quiser os nomes, será necessária uma tabela de mapeamento.
- `Valor prêmio.` foi assumido como o valor da parcela; confirmar na primeira
  coleta em modo sombra.
- Não há boleto nesta fonte; o operador continua abrindo o portal para pagar.

## Completude e diff

Decisão de 2026-12-06: a janela oficial é de **90 dias**. O adapter consulta
`dataFinal = hoje` e `dataInicial = hoje - 90 dias`, percorre todas as páginas e
valida que não há duplicidade.

Para não regularizar parcela antiga por engano, o `AdapterFetchResult` agora
carrega `completed_windows`: a ausência só regulariza pendências cuja
`due_date` esteja dentro do período efetivamente consultado. Parcelas fora da
janela são preservadas.

A fonte só será considerada completa depois que o total coletado for comparado
com a soma dos cards por ramo no modo sombra. Se o consolidado vier menor, a
fonte entra como **parcial** e será avaliado um fallback por ramo.

## Decisões de 2026-12-06

1. **Janela:** 90 dias.
2. **Completude:** percorrer todas as páginas e todas as companhias/ramos; se o
   total não bater com os cards, tratar como parcial e avaliar fallback.
3. **Propostas:** desligadas por padrão (`BRADESCO_COLLECT_PROPOSALS=false`);
   o histórico existente é preservado, sem descarte automático. Decisão
   reversível.
4. **Chave:** usar `Cia`, `Ramo`, `Apólice`, `Item`, `Endosso`, `Prest.` e
   `Data venc.`.
5. **Boleto:** não existe nesta fonte; fica vazio no MVP e é melhoria futura.

## Implementação

- `src/corretor/plugins/bradesco/consulta_expressa.py`: parser puro da tabela,
  localização por cabeçalho, valor brasileiro, produtor e janela de consulta.
- `src/corretor/plugins/bradesco/adapter.py`: abre o portal com o `state.json`,
  entra no iframe `bspn-iframe-submit-dp`, seleciona **Prestações Pendentes**,
  preenche as datas e `corretorSucursal=TODOS`, consulta e pagina até o fim.
- `src/corretor/domain/entities/fetch_window.py` e
  `AdapterFetchResult.completed_windows`: limitam a regularização por ausência.
- Flags: `BRADESCO_COLLECT_PARCELAS=true`,
  `BRADESCO_COLLECT_PROPOSALS=false`, `BRADESCO_PRESTACOES_DAYS=90`,
  `BRADESCO_PRESTACOES_MAX_PAGES=500`.
- A sessão do portal expira rápido; ao detectar `Access Gateway`/403 o adapter
  levanta `AdapterSessionExpired` e o fluxo existente de renovação assume.

## Validação real (2026-12-06)

- Coleta com sessão nova: `SUCCESS`, **4 itens**, 4 novos, 0 resolvidos.
- Segunda execução no mesmo banco: `SUCCESS`, 4 itens, **0 novos/0 resolvidos**
  (idempotente).
- Janela confirmada: `2026-09-07` a `2026-12-06` (90 dias).
- 4 `external_id` distintos; combinações `Cia/Ramo`: `186/515` (1), `244/927`
  (2) e `244/990` (1). Todos com `producer` preenchido e 4 pendências
  `DETECTADA`.
- O modal **“Sua senha expira em breve”** é fechado em **“Mais tarde”** em
  todas as páginas/frames; nunca em “Atualizar agora”. A segunda coleta real
  registrou o fechamento no log.
- O botão **“PRÓXIMA PÁGINA”** é localizado por texto, sem diferenciar
  maiúsculas/acentos e aceitando `button`, `input` ou link.
- No banco da operação, a primeira coleta criou as 4 `PARCELA` do Bradesco e a
  segunda confirmou 0 novos/0 resolvidos. As 5 `PARCELA` antigas eram da
  seguradora **Demo** e não foram tocadas.
- O banco e as evidências do ensaio em staging eram temporários e foram
  apagados; os artefatos da coleta real seguem a retenção normal.
- **Headless não funciona:** o portal redireciona a sessão para o login. A
  coleta consolidada exige navegador visível (`BRADESCO_HEADLESS=false`); em
  servidor, usar Xvfb/noVNC.

## Execução em background (Xvfb)

O portal rejeita headless, então o Chrome precisa ser “headed”. Para rodar sem
janela na tela do operador, use um display virtual:

- `tools/collect_bradesco_background.sh`: coleta via CLI no Xvfb.
- `tools/run_panel_background.sh`: sobe o painel/uvicorn no Xvfb; o botão
  **“Coletar agora”** do `/plugins` e o scheduler também rodam sem janela.
  O painel continua acessível em `http://127.0.0.1:8001`; para outra porta,
  use `PORT=6060 tools/run_panel_background.sh`.

Com o painel rodando no Xvfb, o `/sessions` abriria o navegador no display
virtual. Para renovar manualmente, rode em outro terminal, no display real:

```bash
DISPLAY=:0 uv run python tools/renew_bradesco.py \
  --state data/sessions/bradesco.json \
  --result data/sessions/bradesco-renewal.json \
  --url "https://wwwn.bradescoseguros.com.br/pnegocios2/wps/portal/portaldenegociosnovo/" \
  --timeout 600
```

A sessão expira rápido: faça o login visível e rode a coleta em seguida. O
auto-login continua dependendo de credenciais no keyring e pode cair em
captcha/MFA; nesse caso, a intervenção manual é obrigatória.

## Modo sombra (em andamento)

Critério do `docs/PLANO.md` (1.1): 100% das pendências da conferência manual no
painel por **3 dias úteis consecutivos**, com divergências registradas sem
credenciais. A referência manual é a soma dos cards **Parcelas em Atraso** por
Cia/Ramo. 2026-12-06 foi domingo e não conta como dia útil.

| Dia útil | Coleta | Itens | Novos | Resolvidos | Cia/Ramo | Conferência manual | Resultado |
|---|---|---|---|---|---|---|---|
| 2026-12-07 (seg) | `SUCCESS` via `/plugins` | 4 | 0 | 0 | `186/515`=1, `244/927`=2, `244/990`=1 | confirmado pelo operador: cards batem | 1/3 confirmado |
| 2026-12-08 (ter) | | | | | | | |
| 2026-12-09 (qua) | | | | | | | |

Observações:

- A coleta de 07/12 usou uma sessão já aberta; o fluxo de renovação do
  `/plugins` não foi exercitado nesse dia (coberto por testes).
- O contador do card capturado na descoberta de 06/12 mostrava 1 “Outras em
  atraso”. Como ele não identifica o Cia/Ramo, não serve sozinho como
  conferência; a comparação deve ser feita nos três cards por ramo.
- Só promover o manifest para `ready` quando os três dias fecharem com 100% de
  correspondência.

## Pendências

1. Repetir a conferência dos **4 registros** contra os cards por ramo nos dias
   08–09/12. O dia 1 (07/12) foi confirmado pelo operador. Se algum dia não
   bater, tratar a fonte como parcial e avaliar o fallback por ramo.
2. Confirmar que `Valor prêmio.` é o valor devido da parcela.
3. Decidir o destino das propostas já abertas no banco (o histórico está
   preservado; nada é descartado automaticamente).

## Evidências

Artefatos locais da sessão guiada (contêm PII e cookies de sessão; **não
commitar**):

`data/discovery/bradesco/20261206T190009Z/`

- `summary.md`: resumo estrutural, sem valores de campos;
- `bodies/`: HTML das páginas e das respostas;
- `trace.zip`: trace do Playwright, iniciado após o login;
- `state.json` / `state-final.json`: sessão (sensível).

As capturas de 30/10/2026 foram expurgadas em 07/12/2026 por estarem fora da
retenção de 30 dias. A captura de 06/12 permanece até a confirmação dos cards
por ramo; depois deve ser expurgada.
