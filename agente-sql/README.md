# Agente SQL (Python, local)

O agente e o gerador do banco só usam a biblioteca padrão do Python (3.11+).
O servidor MCP precisa do pacote `mcp` (veja `requirements.txt`).

## Configurar

O agente-sql lê o `.env` único do projeto (`projeto_agentes/.env`, ou o arquivo apontado por
`PRISMA_ENV_FILE`), o mesmo dos outros agentes. Veja `projeto_agentes/.env.example`.

1. Preencha as credenciais da Pluggy (`PLUGGY_CLIENT_ID`, `PLUGGY_CLIENT_SECRET` e `PLUGGY_ITEM_IDS`,
   com o itemId de cada banco separado por vírgula) e a chave do Gemini (`GOOGLE_API_KEY`).
2. O banco é o de `PRISMA_APP_DB` (padrão `~/.prisma/app/prisma.db`).

O `.env` é a fonte única. Um `config.json` nesta pasta (o jeito antigo, com as chaves `pluggy_client_id`,
`pluggy_client_secret`, `pluggy_item_ids`, `gemini_api_key`, `gemini_model` e `banco`) só é lido quando não
existe `.env`, com um aviso.

## Gerar o banco

```
python gerar_banco.py
```

Cria o banco de `PRISMA_APP_DB`. Ordem da carga: `POST /auth`, `/categories`, `/items/{id}`, `/accounts`, `/bills` (só cartões; segue sem faturas se o conector não tiver) e `/v2/transactions`. Tudo é baixado antes de gravar; as tabelas da Pluggy são recriadas a cada carga e a `category_override` (recategorizações do usuário) é mantida. Rodar de novo só traz o que a Pluggy já sincronizou com o banco: conexões do Meu Pluggy são atualizadas no meu.pluggy.ai (ou pela sincronização automática).

| Tabela | O que guarda |
|---|---|
| `category_dim` | árvore de categorias da Pluggy (até 3 níveis, `categoria_pai_id`) |
| `item_dim` | cada conexão com um banco |
| `account_dim` | contas e cartões, com saldo, fatura aberta e limites atuais |
| `bill_fact` | faturas fechadas dos cartões |
| `transaction_fact` | uma linha por transação ou parcela; `chave_estavel` não muda se a Pluggy recriar a transação |
| `category_override` | categorias corrigidas pelo usuário (pela `chave_estavel`) |

O agente só consulta as views: `vw_registers` (transações com as regras de gasto e categoria), `vw_contas`, `vw_faturas` e `vw_parcelamentos`. No cartão, a `vw_contas` traz a `fatura_fechada` (última fatura da `bill_fact`, a que vai ser paga) e a `fatura_aberta` (compras sem fatura até o próximo fechamento); o `balance` que a Pluggy manda para cartão não é o valor de nenhuma fatura e não é usado. As colunas são em português e diferem das tabelas do app Android, por isso o `prisma.db` copiado do celular não serve para o agente-sql.

## Rodar o agente

```
python agente.py
```

Fluxo (agente com ferramentas, function calling do Gemini):

1. o Gemini recebe a descrição das views e a pergunta;
2. antes de filtrar, ele descobre os valores exatos com as ferramentas de descoberta:
   `listar_bancos`, `listar_itens` (contas e cartões), `listar_categorias` (com filtro, sem diferenciar acento)
   e `buscar_descricao` (lojas, serviços e pessoas nas descrições). Elas devolvem só nomes, quantidades e
   datas, nunca valores em R$;
3. calcula com `executar_sql`, que passa pela proteção abaixo; se o SQL falhar ou vier vazio, ele corrige
   ou investiga de novo;
4. responde em texto. Limites: 8 rodadas com o Gemini e 3 erros de SQL; na última rodada ele é obrigado
   a responder. Cada pergunta é independente: não há histórico.

### Proteção do SQL (`guardas.py`, só biblioteca padrão)

Fica aqui porque o SQL só existe dentro deste agente: quem executa é quem consegue barrar.

| Proteção | Como |
|---|---|
| Validação do SQL | o próprio SQLite confere cada leitura (`set_authorizer`): só `SELECT`/`WITH`, só as views `vw_registers`, `vw_contas`, `vw_faturas` e `vw_parcelamentos` (as views leem as tabelas por dentro), sem `PRAGMA`, `ATTACH`, escrita, `sqlite_master` nem funções como `load_extension`; uma instrução por vez |
| Execução | banco somente leitura (`mode=ro` e `query_only`), até 5 s e 200 linhas |
| Correção | se o SQL for recusado ou falhar, o Gemini recebe o erro e corrige (até 3 erros) |

O **filtro de entrada** (manipulação, "só finanças") e o **guardião** dos valores da resposta ficam no
**orquestrador** (`projeto_agentes/orquestrador/guardas.py`), que é o ponto de entrada único. O guardião
confere cada R$ da resposta contra as linhas que este agente devolve em `dados`.

A ferramenta MCP devolve também `status`: `sucesso` ou `erro_sql` (o mesmo valor fica em `metricas.db`).
No benchmark (`avaliar.py --hoje 2026-11-25`), a proteção manteve o acerto de fatos (21/46 antes e depois)
e zerou os erros de SQL (2 → 0) com a segunda tentativa.

## Rodar como servidor MCP

O mesmo agente, exposto como a ferramenta `consultar_financas(pergunta)` para um orquestrador
(CrewAI, LangGraph), o Claude Desktop/Code ou o VS Code:

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt      (Linux/Mac: .venv/bin/pip)
.venv\Scripts\python servidor_mcp.py
```

A ferramenta devolve `resposta` (texto), `sql` (consulta executada) e `dados` (linhas do banco).
Em caso de falha do Gemini, devolve `erro`. Os logs (`[SQL]`, `[Resultado]`) vão para o stderr,
porque no modo stdio o stdout é usado pelo protocolo.

Exemplo de configuração num cliente MCP (ajuste os caminhos):

```json
{
  "mcpServers": {
    "agente-sql": {
      "command": "C:/caminho/agente-sql/.venv/Scripts/python.exe",
      "args": ["C:/caminho/agente-sql/servidor_mcp.py"]
    }
  }
}
```

## Métricas e avaliação

### Preparar o benchmark

Execute os comandos a partir de `agente-sql/`. O Python precisa ser 3.11 ou superior, e o `.env`
deve conter a chave Gemini (`GOOGLE_API_KEY`), o modelo (`GEMINI_MODEL`) e o banco (`PRISMA_APP_DB`).
Não compartilhe esse arquivo.

O benchmark usa `benchmark/casos.jsonl`: 44 perguntas, cada uma com um **SQL de referência** e o tipo
de fato de cada coluna (`brl`, `contagem`, `data`, `mes` ou `texto`). O gabarito não é escrito à mão: é
gerado rodando o SQL de referência no banco configurado. Para resultados comparáveis, aponte `PRISMA_APP_DB`
(ou `banco` no `config.json`) para o snapshot de 25/11/2026, incluindo `-wal` e `-shm` se existirem. Um banco
Pluggy recém-gerado tem outros dados e outro gabarito.

**Regras do conjunto**

- Toda pergunta tem período explícito, como a pessoa perguntaria ("em outubro de 2026", "até hoje").
- "Gastei" = `valor_gasto` **até hoje**. Parcelas futuras não são gasto: têm perguntas próprias
  ("quanto ainda vou pagar de parcelas?").
- O caso passa se **todos os fatos esperados** estiverem na resposta. Fatos a mais (o período, uma
  contagem) não reprovam, porque o agente é orientado a dizer o período.

Para ver o gabarito sem chamar o Gemini:

```
python avaliar.py --so-gabarito
```

### Executar a avaliação

```
python avaliar.py --hoje 2026-11-25                       # todos os casos
python avaliar.py --hoje 2026-11-25 --mostrar-respostas   # mostra a resposta dos casos que falharam
python avaliar.py --casos outro.jsonl --hoje AAAA-MM-DD   # outro conjunto ou outra data
```

O CSV antigo (`../projeto_agentes/perguntas_respostas_prisma(in).csv`) ainda é aceito com `--csv`, também
comparando por inclusão. Ele mistura parcelas futuras com gastos e não tem período nas perguntas, então
não serve como referência de acerto.

| Resultado | Significado |
|---|---|
| `FATOS_OK` | Todos os fatos esperados (R$, datas, meses, contagens, nomes) aparecem na resposta. |
| `FATOS_FALTANDO` | Falta pelo menos um fato; a linha seguinte diz qual. |
| `GABARITO_ERRO` | O SQL de referência falhou no banco configurado. |
| `FALHA_<tipo>` | O agente falhou antes de produzir uma resposta avaliável (conta como erro). |

Os IDs `q-...` vêm do texto da pergunta e não mudam se a ordem das linhas mudar. Código de saída `0`
significa que todos os casos passaram.

**Resultado em 26/11/2026** (snapshot de 25/11/2026, `gemini-flash-lite-latest`): **37 de 44 (84%)**, sem
falhas. Dos 7 erros, 4 são de período ("até hoje" sem data inicial entendido como mês ou ano atual), 1 é
o nome da conta do Santander e 2 são filtros de categoria. O método antigo dava 21 de 46, mas misturava
parcelas futuras e exigia igualdade exata de fatos.

O comparador não avalia o texto inteiro (contexto e clareza); trate a nota como indicador.

Opcionalmente, acrescente um juiz LLM para relevância, clareza e fundamentação:

```
python avaliar.py --hoje 2026-11-25 --juiz-llm
```

O juiz faz chamadas adicionais ao Gemini e envia a pergunta, o gabarito e a resposta gerada ao
provedor. Use essa opção apenas se estiver de acordo com esse envio e com o custo/limite de chamadas.
O resultado `JUIZ_OK`/`JUIZ_DIVERGE` é complementar e não substitui a comparação determinística nem
a revisão humana.

### Observar as métricas

Cada operação do CLI/MCP e cada resposta gerada durante a avaliação grava uma linha em
`metricas.db`, separado do banco financeiro e ignorado pelo Git. Veja um resumo acumulado:

```
python metricas.py
```

O resumo apresenta taxa de sucesso operacional, contagem por resultado, latência p50/p95, tokens
reportados e operações do juiz LLM. A taxa operacional não mede se a resposta está correta: uma
consulta sem erro SQL pode ainda responder incorretamente. `sucesso` significa que o fluxo terminou
sem erro de execução SQL; `erro_sql` indica falha ao executar a consulta e `falha` indica erro não
recuperado no fluxo.

Para inspecionar as últimas operações e as latências por etapa, abra `metricas.db` com um visualizador
SQLite ou execute esta consulta:

```sql
SELECT iniciado_em, componente, resultado, tipo_erro,
       ROUND(duracao_ms) AS duracao_ms, etapas_ms,
       chamadas_llm, tentativas_llm, tokens_entrada, tokens_saida, tokens_total,
       tokens_completos, linhas_sql, cortado
FROM operacoes
ORDER BY iniciado_em DESC
LIMIT 20;
```

`etapas_ms` é um objeto JSON com tempos de `geracao_sql_ms`, `execucao_sql_ms` e
`geracao_resposta_ms`. `tokens_*` só vêm do `usageMetadata` devolvido pelo Gemini; `NULL` significa
que o provedor não informou o uso. `tokens_completos = 0` indica que pelo menos uma chamada daquela
operação não teve uso de tokens disponível. As chamadas do juiz são marcadas com `componente =
'juiz_llm'` e não entram na taxa de sucesso do agente.

As métricas não persistem pergunta, SQL, resposta, linhas do banco ou credenciais. O banco cresce
localmente conforme as operações são executadas; remova ou arquive `metricas.db` se quiser começar
um período de medição novo.
