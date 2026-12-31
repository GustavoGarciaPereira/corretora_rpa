# PRD: Automação do controle diário de parcelas pendentes nas seguradoras

> **Decisão de escopo (2026-12-19): single-operator local.** O painel é operado
> por uma única pessoa na máquina local (loopback ou VPN/SSH), sem autenticação
> multiusuário, papéis ou acesso próprio de produtores nesta versão. O produtor
> continua sendo um atributo da apólice para filtro e relatório, não um usuário
> do sistema. Ficam fora do escopo atual login de produtor/gestor, escopo por
> produtor e operação multi-corretora.
>
> **Atualização (2026-12-31): login single-operator.** Foi adicionado login
> opcional do operador (`AUTH_ENABLED=true`, senha em hash no env/keyring,
> sessão assinada, logout e rate limit) para permitir acesso remoto autenticado
> (ex.: ngrok com HTTPS). Continua sem papéis, sem login de produtor e sem
> multiusuário; `PANEL_LOCAL_ONLY=false` exige o login ativo.
>
> **Escopo da v1 (2026-12-26):** definido em `docs/V1.md` — operação local
> single-operator de Bradesco + Allianz com coleta diária auditável e painel
> consolidado. Critérios objetivos de saída e itens explicitamente pós-v1
> (Porto, criptografia em repouso, multi-worker, multiusuário, alertas
> externos, API oficial/ERP) ficam congelados ali.

## 1. Alinhamento Estratégico

* **Problema:** A equipe precisa entrar diariamente no portal de cada seguradora, com 4 a 5 cliques por consulta, para descobrir se há parcelas pendentes. O controle é fragmentado e manual, e uma parcela não percebida pode deixar o cliente sem cobertura e gerar perda de comissão.
* **Objetivo do Negócio:** Centralizar a verificação diária em uma única visão, reduzir o esforço operacional e garantir que nenhuma parcela pendente passe despercebida, permitindo crescer a carteira sem aumentar o time na mesma proporção.
* **Métricas de Sucesso (KPIs):**
  * Reduzir em ≥ 90% o tempo diário dedicado à conferência manual nos portais.
  * 100% das parcelas pendentes disponíveis no painel em até 1 dia útil após aparecerem no portal, com zero casos de “sem pendências” causados por falha de coleta.

## 2. Personas & Histórias de Usuário

* **Persona Principal:** Operador de carteira da corretora, responsável por conferir pendências, acionar produtores/clientes e atualizar o controle.
* **Personas Secundárias:** Produtor de seguros (referência da carteira; não é usuário do sistema nesta versão); e gestor da corretora, que monitora volume, atrasos e confiabilidade da operação no painel local.
* **User Stories:**
  * Como operador da corretora, eu quero uma lista consolidada das parcelas pendentes de todas as seguradoras para não precisar acessar cada portal diariamente.
  * Como operador, eu quero identificar o que é novo, o que está a vencer e o que já venceu para priorizar meu trabalho.
  * Como operador, eu quero registrar ação, novo vencimento, data limite e responsável para acompanhar o tratamento de cada pendência.
  * ~~Como produtor, eu quero visualizar as pendências dos meus clientes para orientá-los antes do vencimento.~~ *(Fora do escopo single-operator: o produtor é filtro da carteira, sem login próprio.)*
  * Como gestor, eu quero ver indicadores e o status da coleta de cada seguradora para confiar nos dados exibidos.
  * Como administrador, eu quero habilitar uma nova seguradora por configuração para ampliar a cobertura sem desenvolver uma nova funcionalidade.

## 3. Escopo da Funcionalidade

### O que entra (In Scope)

* **Escopo atual:** coleta automática diária, somente leitura, das **propostas pendentes** nas seguradoras ativas, preferencialmente pela **API oficial** quando disponível.
* **Evolução prevista:** parcelas em atraso de apólices emitidas, já implementadas no plugin Bradesco atrás da flag `BRADESCO_COLLECT_PARCELAS`.
* Separação explícita entre os tipos **Parcela** (apólice emitida) e **Proposta** (1ª parcela/CCB aguardando emissão), com filtro no painel.
* Painel consolidado com seguradora, tipo, segurado, apólice/proposta, ramo, número da parcela, vencimento, valor, produtor e status.
* Destaque de pendências novas, a vencer nos próximos 7 dias e vencidas.
* Workflow de status: Detectada, Em análise, Avisada, Regularizada, Vencida e Descartada.
* Registro de data da ação, ação, novo vencimento, data limite, responsável, produtor e observações.
* Visão **Planilha** e exportação CSV no formato do controle operacional, com DATA AÇÃO, CIA, TIPO, SEGURADO, RAMO, FORMA PAGTO, VENCIMENTO, PARCELA PENDENTE, VIGENCIA AJUSTADA, AÇÃO, PRODUTOR, NOVO VENC, DATA LIMITE e STATUS.
* Filtros por seguradora, tipo, status, segurado, apólice e produtor; busca textual.
* Resumo com total de pendências abertas, a vencer, vencidas e seguradoras com falha de coleta.
* Histórico de alterações de status e de campos de tratamento.
* Status de saúde da coleta por seguradora: última execução, último sucesso e indicação de dados desatualizados.
* Execução manual da coleta sob demanda.
* Exportação CSV da visão filtrada.
* Inclusão e ativação de novas seguradoras por configuração, com validação antes de entrar em operação.
* Resiliência a mudanças na estrutura dos portais: continuar coletando quando possível e sinalizar falha sem gerar dados incorretos.

### O que NÃO entra (Out of Scope)

* Pagamento, emissão de boleto, cancelamento ou alteração de apólice.
* Notificação automática ao cliente por WhatsApp, e-mail ou SMS nesta versão.
* Integração bidirecional com ERP/CRM; o MVP entrega painel próprio e exportação CSV.
* Conciliação de comissões.
* Outros tipos de pendência, como sinistros, renovações e documentos.
* Multiusuário avançado, papéis/permissões de equipe, login de produtor e operação multi-corretora (escopo single-operator; o login single-operator simples está incluído).
* Aplicativo mobile.
* Qualquer tentativa de contornar MFA, captcha ou mecanismos de segurança dos portais.

## 4. Regras de Negócio e Critérios de Aceitação

### Regras de Negócio

* **Definição de parcela pendente:** parcela de apólice já emitida que o portal apresenta como em aberto/não paga; parcelas quitadas não entram no controle.
* **Definição de proposta pendente:** proposta aguardando emissão, com 1ª parcela (CCB) pendente. Não deve ser confundida com parcela de apólice emitida; o painel precisa exibir o tipo.
* **Identidade única:** seguradora + tipo + apólice/proposta + número da parcela + vencimento. Reexecuções não podem duplicar pendências, históricos ou alertas.
* **Status da planilha:** pendências abertas aparecem como `PENDENTE`; regularizadas como `REGULARIZADA`; vencidas como `VENCIDA`; descartadas como `DESCARTADA`.
* **Frequência:** coleta automática em dias úteis, no fuso America/Sao_Paulo, com possibilidade de execução manual.
* **Regularização automática:** uma parcela só pode ser marcada como Regularizada por ausência quando a coleta da seguradora terminar com sucesso. Em caso de falha, os status anteriores são preservados.
* **Reaparecimento:** se uma parcela regularizada reaparecer em coleta posterior, ela deve ser reaberta como Detectada e sinalizada para o operador.
* **Vencimento:** pendências abertas com vencimento anterior à data atual devem ser classificadas como Vencidas diariamente.
* **Atualidade dos dados:** se a última coleta bem-sucedida de uma seguradora tiver mais de 26 horas, o painel deve indicar “dados desatualizados”.
* **Falha explícita:** falha de coleta nunca pode ser exibida como ausência de pendências. Resultados parciais devem ser identificados como tais.
* **Descarte:** a mudança para Descartada exige justificativa registrada e não reabre automaticamente se a parcela reaparecer; o caso deve ser sinalizado.
* **Acesso:** operação single-operator na máquina da corretora (loopback ou VPN/SSH) ou acesso remoto autenticado com `AUTH_ENABLED=true`; toda alteração de tratamento e coleta registra autor/origem e diff de campos para auditoria; produtor é atributo da carteira, não usuário.
* **Privacidade:** CPF e demais dados pessoais devem ser mascarados quando não essenciais, com controle de acesso e retenção definida. As evidências de coleta são expurgadas após 90 dias por padrão (`EVIDENCE_RETENTION_DAYS`).
* **Somente leitura:** nenhuma ação financeira ou alteração de apólice pode ser executada pela solução.
* **Nova seguradora:** só pode ser ativada após validação de coleta e deve aparecer no painel de saúde com seu status.

### Critérios de Aceitação (Gherkin/Cenários)

* **Cenário 1: Coleta diária com pendências**
  * **Dado que** as seguradoras cadastradas estão ativas e acessíveis
  * **Quando** a coleta diária for executada
  * **Então** o painel deve exibir todas as pendências consolidadas com seguradora, tipo, segurado, apólice/proposta, ramo, parcela, vencimento, valor, produtor e status
  * **E** as pendências novas devem ser destacadas
  * **E** o resumo e a data da última coleta devem ser atualizados
  * **E** uma nova execução no mesmo dia não pode gerar duplicatas

* **Cenário 2: Portal indisponível ou estrutura alterada**
  * **Dado que** uma seguradora está ativa, mas o portal está fora do ar ou sua estrutura mudou
  * **Quando** a coleta for executada
  * **Então** a seguradora deve ser marcada com falha de coleta ou dados desatualizados
  * **E** o painel deve preservar as pendências da última coleta bem-sucedida
  * **E** o operador deve receber um aviso explícito com opção de nova tentativa
  * **E** o sistema não pode exibir “nenhuma pendência” como se a consulta tivesse sido concluída

## 5. Experiência do Usuário (UX) & Estados da Tela

* **Comportamento de Carregamento:** ao executar a coleta, iniciar a atualização em background e manter o painel interativo; exibir spinner e progresso por seguradora, mantendo os dados anteriores visíveis com o selo “atualizando”, evitando tela em branco. O botão não deve bloquear a navegação nem os filtros.
* **Resumo do painel:** os cards “Pendências abertas”, “Vencendo em 7 dias” e “Vencidas” refletem os filtros de **seguradora, tipo e busca**; o filtro de **status** altera apenas a tabela, porque os cards são o recorte de pendências abertas. O card “Seguradoras com pendência · de N” acompanha o filtro de seguradora.
* **Empty State (Estado Vazio):** se todas as seguradoras ativas concluírem com sucesso e não houver pendências, exibir “Nenhuma parcela pendente encontrada”, com horário da última coleta e próxima execução prevista. Se alguma seguradora falhar, exibir estado parcial com “Não foi possível verificar X seguradora(s)” e botão de nova tentativa — nunca um vazio genérico.
* **Fluxo de Erro:** exibir banner por seguradora com o motivo resumido, a data do último sucesso e ação de tentar novamente. Manter os dados anteriores visíveis com o selo “desatualizado desde...”, registrar a ocorrência para auditoria e destacar o problema no resumo do painel.
* **Sessão expirada:** ao final de uma coleta com sessão inválida, tentar login automático com credenciais no cofre e repetir a coleta após sucesso. Se o portal exigir reCAPTCHA/MFA, deve oferecer reconexão manual, nunca contornar a proteção e manter um aviso amigável com as seguradoras afetadas. A sessão renovada é salva automaticamente.
