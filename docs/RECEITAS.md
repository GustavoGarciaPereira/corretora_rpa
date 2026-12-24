# Receitas declarativas (`mode: recipe`)

Uma receita permite adicionar ou corrigir uma seguradora cujo portal entrega
parcelas em HTML **sem escrever código Python**: o plugin é só
`manifest.yaml` + `recipe.yaml`. O núcleo executa a receita com o adapter
genérico `RecipeAdapter`.

## Estrutura do plugin

```
<PLUGIN_PATHS>/<slug>/
  manifest.yaml    # mode: recipe, status: discovery|ready, capabilities: [read_only]
  recipe.yaml      # estratégia de extração versionada
```

Não é necessário `plugin.py`/`adapter.py` para plugins em `mode: recipe`.
`corretor plugin check <slug>` valida a receita e mostra bloqueios/avisos em
`/plugins`, igual a um plugin Python.

## Exemplo (tabela com cabeçalho)

```yaml
version: 1
kind: PARCELA
source:
  url: https://portal.example/parcelas-pendentes
  url_config: seguradora_parcelas_url   # opcional: chave de config/env do manifest
  state_path_config: seguradora_state_path  # opcional: sobrescreve sessão do manifest
  headless: true
  timeout_ms: 60000
  wait_for:
    - "table[data-testid='parcelas-pendentes']"
  session_expired_selectors:
    - "input[name='password']"
  login_url_contains:
    - "/login"
table:
  selectors:
    - "table[data-testid='parcelas-pendentes']"
    - "table#parcelas"
    - "section.resultados table"
  columns:
    policy_number:
      headers: [Apólice, Proposta]
    insured_name:
      headers: [Segurado, Nome do segurado]
    branch:
      headers: [Ramo, Produto]
    installment_number:
      headers: [Parcela, "Nº da parcela"]
    due_date:
      headers: [Vencimento, Data de vencimento]
    amount_cents:
      headers: [Valor, "Valor (R$)"]
    producer:
      headers: [Produtor, Corretor]
      required: false
    boleto_url:
      headers: [Boleto]
      required: false
      selectors: ["a[href]", a]
      attributes: [href]
    external_id:
      headers: ["ID externo", Código]
      required: false
```

Regras da tabela:

- `selectors` da tabela é uma lista de fallback, tentada na ordem.
- Colunas são mapeadas **pelo texto do cabeçalho**, nunca por posição; a lista
  `headers` aceita sinônimos (comparação ignora acentos, caixa e espaços).
- Se um campo obrigatório (`policy_number`, `insured_name`, `branch`,
  `installment_number`, `due_date`, `amount_cents`) não tiver cabeçalho
  reconhecido, a coleta falha explicitamente (`AdapterError`), nunca retorna
  lista vazia por engano.
- `selectors`/`attributes` no campo extraem o valor de um descendente da
  célula (por exemplo, `href` do link do boleto); sem eles, usa o texto da
  célula.
- Tabela encontrada com cabeçalho válido e zero linhas é um snapshot vazio
  legítimo. Tabela ausente ou linha com número de colunas diferente falha.

## Exemplo (registros/cards)

```yaml
version: 1
records:
  selectors: ["article[data-testid='parcela']", ".parcela"]
  empty_text: ["Nenhuma parcela pendente"]
  fields:
    policy_number:
      selectors: ["[data-field='policy']", "strong"]
    insured_name:
      selectors: [".segurado", "h3"]
    branch:
      selectors: [".ramo", "[data-field='branch']"]
    installment_number:
      selectors: [".parcela"]
    due_date:
      selectors: [".vencimento"]
    amount_cents:
      selectors: [".valor"]
    boleto_url:
      selectors: ["a.boleto", "a[href]"]
      attributes: [href]
      required: false
```

Em `records`, cada campo tem sua lista de seletores de fallback. Se nenhum
registro for encontrado, só é aceito como snapshot vazio quando a página
contém um dos textos de `empty_text`; caso contrário falha como suspeita de
mudança de layout.

## Campos aceitos

Obrigatórios: `policy_number`, `insured_name`, `branch`, `installment_number`,
`due_date`, `amount_cents`.

Opcionais: `producer`, `boleto_url`, `boleto_code`, `external_id`, `deadline`,
`alerts`, `payment_method`, `adjusted_vigency`, `insurer_status`.

Tipos são inferidos do campo: datas em `dd/mm/aaaa`, `dd/mm/aa`,
`aaaa-mm-dd` ou `dd-mm-aaaa`; valor em reais com vírgula/ponto (convertido para
centavos); parcela como inteiro >= 1. `kind` no topo é `PARCELA` (padrão) ou
`PROPOSTA`. O adapter relata apenas o tipo configurado como concluído, então
uma receita de `PARCELA` não regulariza `PROPOSTA`.

## Seletores proibidos e validação

- Proibido seletor posicional/frágil: `:nth-child`, `:nth-of-type`,
  `:first-child`, `:last-child`, `:eq(...)`, `:nth(...)`, XPath (`/html/...`,
  `//...`) e classes geradas (`_ngcontent-*`, `_nghost-*`, `ng-reflect-*`).
- Chaves desconhecidas, campos ausentes, listas vazias e `required: false` em
  campo obrigatório são rejeitados no carregamento da receita (`PluginError`).
- Receita inválida não derruba a plataforma: o plugin fica fora da coleta e o
  erro aparece em `/plugins`; `corretor plugin check <slug>` mostra o detalhe.

## Validação antes de gravar

Depois da extração, os dados passam por `normalize_items` (apólice/segurado
presentes, parcela >= 1, valor não negativo, data válida, duplicidade por
chave) e só então pelo diff/transação do store. Falha de layout/valor vira
`FAILED`/`PARTIAL` explícito com evidência salva pelo job de coleta.

## Testes obrigatórios

Todo adapter DOM/receita deve ter fixtures anonimizadas e testes de mutação
cobrindo mudança de classe, ordem de colunas, wrappers extras e labels
alternativos, além de rótulo obrigatório desconhecido falhando. Exemplo:
`tests/plugins/test_recipe_extractor.py`; o plugin de exemplo contra fixture é
`tests/plugins/fixtures/recipes/recipe_porto/`.

## Como adicionar/ajustar uma receita

1. Crie o diretório do plugin em `PLUGIN_PATHS` com `manifest.yaml`
   (`mode: recipe`, `status: discovery`, `capabilities: [read_only]`) e
   `recipe.yaml`.
2. Rode `uv run python -m corretor.cli plugin check <slug>`.
3. Adicione uma fixture HTML anonimizada e testes de mutação.
4. Valide uma coleta real `SUCCESS` (modo sombra) e mude `status` para `ready`.
5. Para mudanças simples de layout, ajuste `headers`/`selectors` na receita e
   repita os testes; não é necessário alterar o núcleo.
