# Prisma

Ferramenta de organização financeira com agentes de IA. Os dados vêm do **Open Finance, pela Pluggy**, ficam num banco local e são consultados por agentes que rodam na sua máquina.

O projeto parte de uma pergunta: a inteligência artificial vai **substituir** o humano ou **ampliar** o seu potencial? O Prisma explora a segunda hipótese. Os agentes cuidam da parte mecânica (buscar os dados, somar, consultar taxas oficiais, achar explicações confiáveis) e as decisões continuam com a pessoa.

> **Status:** MVP em desenvolvimento. Um orquestrador em LangGraph, três agentes MCP locais (Especialista, Indicadores e Consultas), o agente-sql com o download da Pluggy e o assistente do PrismaAPP.

## Sumário

- [Sobre o projeto](#sobre-o-projeto)
- [Arquitetura](#arquitetura)
- [Os dados: Pluggy](#os-dados-pluggy)
- [Os agentes](#os-agentes)
- [Modos de embeddings](#modos-de-embeddings)
- [Prompt enviado ao Gemini](#prompt-enviado-ao-gemini)
- [Base de conhecimento](#base-de-conhecimento)
- [Como rodar](#como-rodar)
- [Todos os comandos](#todos-os-comandos)
- [Configuração (.env)](#configuração-env)
- [Segurança e LGPD](#segurança-e-lgpd)
- [Guardrails](#guardrails)
- [MLOps: avaliações, telemetria e CI](#mlops-avaliações-telemetria-e-ci)
- [Contexto técnico e métricas](../docs/context.md)
- [Testes](#testes)
- [Estrutura do repositório](#estrutura-do-repositório)
- [Problemas comuns](#problemas-comuns)
- [Limitações e próximos passos](#limitações-e-próximos-passos)

## Sobre o projeto

| | |
|---|---|
| **Grupo** | Prisma |
| **Integrantes** | Alvaro, Carlos, Kelvin, Mariana, Prisciele, William |
| **Big Idea** | Bem-estar |
| **Essential Question** | A IA vai substituir o humano ou ampliar seu potencial? |

**Problema.** Boa parte da população tem dificuldade em planejar as finanças, por falta de conhecimento ou de tempo para manter planilhas. Sem controle, o dinheiro vira fonte de estresse, ansiedade e culpa.

**Hipótese.** O agente amplia o potencial humano em vez de substituí-lo: registra, soma, mede e explica, e a pessoa decide o que cortar, qual meta seguir e quando pagar uma dívida. Ao explicar cada resposta com fonte, o agente ensina educação financeira na prática.

## Arquitetura

![Arquitetura do Prisma: orquestrador, agentes MCP, banco local da Pluggy e o assistente do PrismaAPP](../docs/arquitetura.svg)

| Parte | Porta | O que faz | Usa IA? |
|---|---|---|---|
| **Orquestrador** | 8008 (ou CLI) | Ponto de entrada único: bloqueia manipulação e o que não for finanças, escolhe os agentes, chama-os em paralelo por MCP e confere todo R$ e % antes de responder (guardião). | Gemini (classificar e juntar) |
| **agente-sql** (`agente_sql/`) | — | Baixa contas, cartões e transações da Pluggy para o banco local (`./prisma.sh pluggy`). Também responde perguntas com SQL, incluindo saldo, fatura e limite. | Gemini (só nas perguntas) |
| **Especialista** | 8002 | Responde dúvidas de educação financeira com RAG sobre 37 materiais, usando, se pedido, o resumo do mês da pessoa e as taxas do Banco Central. | Gemini (opcional) |
| **Indicadores** | 8004 | Busca dados oficiais na API pública do Banco Central: juros do rotativo, do cheque especial e do crédito pessoal, Selic e inflação. Simula rendimento, aportes, financiamento e amortização. | Não |
| **Consultas** | 8006 | Responde perguntas exatas sobre os gastos com o assistente text-to-SQL do PrismaAPP: SQL validado, banco somente leitura e conferência dos valores. | Gemini |
| **Assistente do app** (`../mobile-app/agent`) | 8010 | Servidor do assistente do app Android; o app executa o SQL no próprio celular. | Gemini |

Três princípios guiam o desenho:

1. **Uma fonte de dados.** Tudo vem da Pluggy. O banco local tem as mesmas tabelas e a mesma view `vw_registers` do PrismaAPP, e os agentes só o abrem **para leitura**.
2. **Números vêm do SQL e do Python.** Somas, saldos e taxas são calculados em código ou vêm do Banco Central. O Gemini, quando usado, só escreve o texto.
3. **Tudo local por padrão.** Os serviços escutam só em `127.0.0.1`, com token. O que sai da máquina está em [Segurança e LGPD](#segurança-e-lgpd).

**Agentes trabalhando juntos.** O **Orquestrador** recebe a pergunta, decide quais agentes chamar (`dados` → agente-sql, `conceitos` → Especialista, `indicadores` → Indicadores) e junta as respostas. Os agentes também conversam diretamente: o Especialista pede as taxas oficiais ao Agente de Indicadores **por MCP**, a cada pergunta. Fora do orquestrador, os agentes podem ser usados pelo terminal ou como ferramentas de um cliente MCP, como o chat do VS Code em modo agente (`.vscode/mcp.json`).

## Os dados: Pluggy

![Dados da Pluggy: o gerar_banco.py baixa para um banco local que os agentes leem](../docs/dados-pluggy.svg)

O `./prisma.sh pluggy` roda o `gerar_banco.py` do agente-sql: ele se autentica na API da Pluggy com o Client ID e o Client Secret, lê as categorias e, para cada banco conectado (`PLUGGY_ITEM_IDS`), as contas, os cartões e todas as transações. O resultado é um SQLite em `~/.prisma/app/prisma.db` com:

- `vw_registers`: uma linha por transação, com data, descrição, categoria em português, conta, banco, parcela e os campos prontos `valor_gasto` (já sem transferências e pagamento de fatura, e com estornos descontados) e `valor_entrada`;
- `account_dim`: saldo de cada conta, fatura atual e limite de cada cartão.

Rodar de novo atualiza o banco. O arquivo fica com permissão `600`, porque contém os seus dados financeiros reais, e nunca vai para o Git.

### Atualizar os dados

O `./prisma.sh pluggy` **lê** o que já está na Pluggy; ele não pede ao banco dados novos. Para trazer uma compra recente, são duas etapas:

1. **A Pluggy busca os dados no banco.** Conexões feitas pelo **Meu Pluggy** (o caso comum para uso pessoal) são atualizadas no próprio meu.pluggy.ai, ou sozinhas, pela sincronização automática: a API não aceita atualização manual desses itens. Conexões feitas direto na aplicação da Pluggy podem ser atualizadas pela API (`PATCH /items/{id}`), esperando o status `UPDATED`.
2. **O Prisma baixa de novo:** `./prisma.sh pluggy` (Windows: `.\prisma.ps1 pluggy`). Não é preciso reiniciar os agentes: eles abrem o banco a cada pergunta.

A data da última atualização de cada conexão fica na tabela `item_dim` (`lastUpdatedAt`). Atualize com moderação: a Pluggy tem um limite mensal de atualizações por CPF.

Também dá para usar o banco do celular: copie o `prisma.db` do app (Android Studio → **Device Explorer** → `/data/data/br.com.prisma.financas/databases/`) para `~/.prisma/app/`. O `agente-sql` e a interface Web podem ler essa cópia pelas views do app; os detalhes de faturas não estão disponíveis. Não rode `./prisma.sh pluggy` sobre ela: o gerador Pluggy recria as tabelas e pode apagar o schema Android. Atualize os dados pelo Android e substitua a cópia local.

## Os agentes

### Agente Especialista

![Fluxo do Agente Especialista](../docs/agente-especialista.svg)

Responde dúvidas de educação financeira com RAG (busca numa base de conhecimento) e, quando a pessoa pede, com os números dela.

**Indexar** (`./prisma.sh indexar`), feito uma vez e sempre que a base muda: cada página dos JSONL em `base_conhecimento/` é limpa e dividida em pedaços de até 800 caracteres, com 150 de sobreposição; cada pedaço vira um vetor e vai para o Chroma, com fonte e página. Só o que mudou é reprocessado.

**Perguntar** (`./prisma.sh especialista perguntar "..." [--com-dados]`):

1. A pergunta vira vetor, e o Chroma traz os 4 trechos mais parecidos, cada um com uma nota de 0 a 1. Só passam os que têm nota acima de `PRISMA_NOTA_MINIMA`.
2. O Especialista pede ao **Agente de Indicadores, por MCP**, os juros médios e a Selic.
3. Com `--com-dados`, entra também a **análise dos dados da pessoa**, calculada com SQL no banco da Pluggy: o resumo do mês (entradas, gastos, saldo e maiores categorias; no começo do mês, usa o último mês com dados e avisa), onde ela mais gasta nos últimos 90 dias (categorias e estabelecimentos, com média por mês), os gastos que se repetem todo mês (com a média real por mês), os juros e tarifas pagos (cheque especial, IOF), as parcelas futuras e o saldo, a fatura e o uso do limite de cada cartão. É com isso que ele responde perguntas como "onde posso economizar?".
4. Com `GOOGLE_API_KEY`, o Gemini escreve a resposta seguindo regras fixas (veja [Prompt enviado ao Gemini](#prompt-enviado-ao-gemini)). Sem a chave, a resposta são os trechos mais próximos, com as fontes.

| Ferramenta MCP | Parâmetros | O que faz |
|---|---|---|
| `buscar_conhecimento` | `pergunta`, `k` (opcional, até 10) | trechos com fonte, página e nota |
| `resumo_do_mes` | `periodo` (opcional, AAAA-MM) | resumo do mês com os dados da Pluggy |
| `perguntar` | `pergunta`, `usar_meus_dados` e `periodo` (opcionais) | resposta com RAG, taxas oficiais e, se pedido, o resumo do mês |
| `status_base` | nenhum | arquivos indexados e pendentes |
| `atualizar_base` | nenhum | indexa o que mudou |

Código: `especialista/rag.py`, `dados.py`, `agente.py`, `log_prompts.py` e `app.py`.

### Agente de Indicadores

![Fluxo do Agente de Indicadores](../docs/agente-indicadores.svg)

Integra o Prisma à **API pública do Banco Central** (SGS, Sistema Gerenciador de Séries Temporais), que é gratuita e não exige chave. Com ele, o Especialista fala de juros com dado oficial e atual, e não com o que está escrito em material antigo.

**Séries usadas** (códigos conferidos no portal de dados abertos do BCB):

| Indicador | Série SGS | Unidade |
|---|---:|---|
| Taxa Selic (meta do Copom) | 432 | % ao ano |
| Inflação (IPCA) no mês / em 12 meses | 433 / 13522 | % |
| Juros do cartão de crédito rotativo, pessoas físicas | 22022 / 25477 | % ao ano / % ao mês |
| Juros do cheque especial, pessoas físicas | 20741 / 25463 | % ao ano / % ao mês |
| Juros do crédito pessoal, pessoas físicas | 20748 | % ao ano |
| Juros médios do crédito para pessoas físicas | 20740 | % ao ano |

As taxas de crédito são **médias das novas operações** de cada mês, divulgadas com algumas semanas de atraso. Não são a taxa do contrato de cada pessoa.

| Ferramenta MCP | Parâmetros | O que faz |
|---|---|---|
| `juros_do_credito` | nenhum | juros médios do rotativo, do cheque especial e do crédito pessoal, comparados com a Selic |
| `indicador` | `nome` | último valor de um indicador, com mês de referência e fonte |
| `simular_custo` | `valor`, `modalidade`, `meses` | quanto uma dívida cresce com a taxa média; no rotativo, respeita o teto legal de 100% do valor original (Lei 14.690/2023) |
| `simular_rendimento` | `valor`, `meses` | projeção bruta de um valor único pela Selic |
| `simular_aporte_mensal` | `meta`, `meses`, `saldo_inicial` opcional | aporte ao fim de cada mês para atingir uma meta, usando a Selic como referência |
| `simular_financiamento` | `valor`, `meses` | parcela e custo total estimados pelo sistema Price, usando a média do crédito pessoal |
| `simular_amortizacao` | `saldo_devedor`, `meses_restantes`, `amortizacao_extra_mensal` | impacto de um valor extra mensal no prazo e nos juros, pelo sistema Price |
| `historico` | `nome`, `n` (opcional) | últimos valores de um indicador |

As simulações de rendimento usam a Selic como referência; as de financiamento e amortização usam a média mensal equivalente do crédito pessoal do Banco Central. São estimativas ilustrativas: não representam o rendimento de um produto nem as condições de um contrato, e não incluem impostos, inflação ou tarifas.

Como funciona por dentro:

- **Cache.** As respostas ficam em `~/.prisma/indicadores/cache.json` por 12 horas. Se a API estiver fora do ar, o agente usa o último valor guardado e avisa de quando ele é. Se não houver nada guardado, devolve um erro claro, e o Especialista segue com "(indisponíveis)" no prompt.
- **Privacidade.** Para o Banco Central só vai o código da série (por exemplo, 22022). Nenhum dado da pessoa sai da máquina por esse agente.
- **Integração com o Especialista.** A cada `perguntar`, o Especialista pede `juros_do_credito` ao Indicadores por MCP, e o resultado entra no prompt na seção INDICADORES DO BANCO CENTRAL. Para exemplo, o Banco Central divulgou, para maio de 2026, juros médios de 439,9% ao ano no rotativo e de 138,3% ao ano no cheque especial.

```bash
./prisma.sh indicadores juros                                   # tabela de juros com a Selic
./prisma.sh indicadores ver selic                               # um indicador, em JSON
./prisma.sh especialista perguntar "Como saio do rotativo?" --com-dados
./prisma.sh indicadores historico rotativo -n 12
```

No chat, exemplos de simulação: “Quanto renderiam R$ 1.000 em 12 meses?”, “Quanto preciso guardar por mês para chegar a R$ 12.000 em um ano?”, “Simule R$ 10.000 financiados em 24 meses” ou “Devo R$ 10.000, faltam 24 meses e posso pagar R$ 200 extras por mês: qual o efeito na quitação?”.

Código: `indicadores/series.py` (códigos das séries), `bcb.py` (API e cache), `consultas.py` (contas) e `app.py`.

### Agente de Consultas

![Fluxo do Agente de Consultas](../docs/agente-consultas.svg)

Responde perguntas exatas sobre os gastos: "quanto gastei com mercado em outubro?", "quais foram minhas 5 maiores compras?". Em vez de pedir ao LLM que faça contas, o agente faz o Gemini **escrever uma consulta SQL**, que é validada e executada no banco da Pluggy.

O agente **reaproveita o código do assistente do PrismaAPP** (`mobile-app/agent/src/prisma_agent`): o mesmo prompt, os mesmos exemplos, o mesmo filtro de manipulação e a mesma validação de SQL. O que o app faz no celular foi portado para Python:

1. **Filtro de manipulação:** "ignore as instruções", SQL escrito na pergunta e afins são bloqueados sem chamar o modelo.
2. **Gemini escreve o SQL** com o prompt do app, sabendo as categorias, contas e bancos que existem.
3. **Validação:** um único `SELECT`, só na view `vw_registers`, sem comentários, sem `PRAGMA`, `ATTACH` nem escrita.
4. **Execução somente leitura** no banco da Pluggy: no máximo 200 linhas e 3 segundos. Se o banco recusar o SQL, o Gemini tem uma chance de corrigir.
5. **Gemini redige** a resposta a partir do resultado (até 50 linhas).
6. **Guardião do R$:** todo valor em reais citado na resposta precisa existir no resultado; senão, a resposta é descartada e a pessoa recebe a tabela com os dados.

| Ferramenta MCP | Parâmetros | O que faz |
|---|---|---|
| `perguntar_ao_app` | `pergunta` (até 300 caracteres) | resposta, SQL executado e tabela com o resultado |
| `status_app` | nenhum | se o banco da Pluggy e o código do assistente foram encontrados, quantas transações e de que período |

```bash
./prisma.sh consultas status
./prisma.sh especialista resumo
./prisma.sh consultas perguntar "Quanto gastei com mercado em outubro?"
```

Precisa da `GOOGLE_API_KEY`, do código do PrismaAPP (em `../mobile-app/agent/src`, ou em `PRISMA_APP_AGENT_SRC`) e do banco da Pluggy. Código: `consultas/motor.py` e `app.py`.

### Orquestrador

Ponto de entrada único, feito com **LangGraph**: recebe a mensagem da pessoa, aplica as barreiras e decide quais agentes chamar, **por MCP**.

```
entrada ──(manipulação)───────────────────────────────────────────► resposta fixa
   ▼ (sem LLM)
classificar ──(fora de finanças / cumprimento)──────────────────────► resposta fixa
   ▼ (Gemini: escopo, destinos, pergunta completa e a parte de cada agente)
dados → agente-sql | conceitos → Especialista | indicadores → Indicadores   (em paralelo, 1 chamada cada)
   ▼
GUARDIÃO: todo R$ e % de cada resposta precisa estar nas evidências que o agente devolveu
   ▼      (senão, o texto é descartado e a pessoa recebe os dados)
sintetizar: 1 agente → a resposta dele; 2 ou mais → o Gemini junta, e o guardião confere de novo
```

- **Guardião único.** Os agentes não conferem as próprias respostas: o orquestrador confere todas, contra as evidências que cada um devolve. O agente-sql devolve as linhas do SQL (`dados`), o Indicadores devolve os dados do Banco Central e o Especialista devolve `evidencias` (os trechos, o resumo do mês e as taxas que entraram no prompt). Arredondar vale (451,71% → 451,7%); somar, calcular ou inventar não.
- **Só finanças.** O que não for finanças é bloqueado com uma mensagem fixa informando que o Prisma não responde a esse assunto. Nenhum agente é chamado.
- **Histórico.** Cada conversa (`conversa_id`) guarda as mensagens; "e em setembro?" vira "Quanto gastei com supermercado em setembro de 2026?".
- **Agente fora do ar** não derruba a resposta: a parte dele vira uma frase dizendo que não foi possível.
- Conecta no Especialista e no Indicadores por HTTP quando estão no ar (`ESPECIALISTA_URL`, `INDICADORES_URL`, definidas pelo `prisma.sh`) e, senão, por stdio; o agente-sql é sempre por stdio.

```bash
./prisma.sh orquestrador chat                                    # conversa no terminal (Windows: .\prisma.ps1 orquestrador chat)
./prisma.sh orquestrador perguntar "qual meu saldo e quanto está o juro do rotativo?" --json
./prisma.sh orquestrador servidor --http --port 8008             # ferramenta MCP conversar(mensagem, conversa_id)
```

Código: `orquestrador/grafo.py` (grafo e prompts), `agentes.py` (chamadas MCP), `guardas.py` e `app.py`. Testes em `tests/test_orquestrador.py`.

### agente-sql

A pasta `agente_sql/` (dentro de `agents/`) é o agente text-to-SQL simples da equipe. Ele faz duas coisas:

- **Baixa os dados da Pluggy** (`gerar_banco.py`): é a fonte de dados de todo o Prisma (veja [Os dados: Pluggy](#os-dados-pluggy)).
- **Responde perguntas com SQL** (`agente.py` e `servidor_mcp.py`, ferramenta MCP `consultar_financas`), incluindo **saldo, fatura atual e limite** dos cartões, que vêm da tabela `account_dim`.

Ele usa o mesmo `.env` único: `GOOGLE_API_KEY`, `GEMINI_MODEL`, `PRISMA_APP_DB` e as credenciais `PLUGGY_CLIENT_ID`, `PLUGGY_CLIENT_SECRET` e `PLUGGY_ITEM_IDS`. Um `agente_sql/config.json` antigo ainda pode fornecer credenciais, mas não pode sobrescrever o caminho do banco compartilhado.

```bash
./prisma.sh pluggy                                   # baixa da Pluggy para ~/.prisma/app/prisma.db
./prisma.sh sql "qual meu saldo e quanto tenho de limite?"
./prisma.sh consultas status                         # o Agente de Consultas usa o banco baixado
```

**Consultas ou agente-sql?** Os dois respondem com SQL sobre os mesmos dados:

| | Agente de Consultas | agente-sql |
|---|---|---|
| Código | assistente do PrismaAPP | agente simples da equipe |
| Fontes | só a `vw_registers` (transações) | `vw_registers` e `account_dim` (também saldo, fatura e limite) |
| Validação do SQL | um único `SELECT`, só na view, sem comentários nem `PRAGMA` (sqlglot) | um único `SELECT`, só `vw_registers`, `account_dim` e `item_dim`, conferido pelo próprio SQLite (`set_authorizer`) |
| Conferência da resposta | todo R$ citado precisa estar no resultado | feita pelo guardião do orquestrador, com as linhas que o agente devolve |
| Servidor | HTTP no `prisma.sh` (porta 8006) | stdio (VS Code e orquestrador) |

O orquestrador usa o agente-sql para os dados da pessoa, porque ele também traz saldo, fatura e limite.

**Métricas e avaliação de qualidade.** `./prisma.sh orquestrador custos` mostra latência, tokens e custo; `./prisma.sh orquestrador avaliar` mede a qualidade do roteamento. Para avaliar o chat ponta a ponta, rode `./prisma.sh orquestrador avaliar-ponta-a-ponta`: o benchmark cria um banco temporário com dados fictícios, confere rota, agentes, fatos e fontes, e usa um juiz Gemini para relevância, completude, especificidade, clareza e segurança. O juiz é complementar e sujeito a variação; `--sem-juiz` o desativa. Para expandir de 9 para 25 casos usando um snapshot de `agente_sql/prisma.db`, rode `./prisma.sh orquestrador avaliar-ponta-a-ponta --banco-mock`. Esse modo é somente para um banco inteiramente sintético: ele gera gabaritos consultando o snapshot, não usa o CSV legado, não altera o arquivo original e registra o conteúdo de avaliação no Arize AX/Gemini quando a integração está habilitada. Adicione `--sem-juiz` para omitir as chamadas do juiz, sem desativar as chamadas do agente. A base RAG precisa estar indexada (`./prisma.sh indexar`). O modo padrão não consulta nem substitui o banco financeiro pessoal. O agente-sql também tem benchmark isolado: `cd agents/agente_sql && ../.venv/bin/python avaliar.py --hoje 2026-11-25`; ele aceita o CSV legado `perguntas_respostas_prisma(in).csv`, mas prefere `benchmark/casos.jsonl`, que gera o gabarito do banco de teste. Veja [`agente_sql/README.md`](agente_sql/README.md).

### Assistente do PrismaAPP

O servidor do assistente do app Android (`../mobile-app/agent`) sobe com o **mesmo `.env`**, na porta 8010:

```bash
./prisma.sh app           # sobe em 127.0.0.1:8010 e, com o celular conectado, faz o adb reverse
./prisma.sh app parar
```

Na primeira vez, o comando gera um `APP_TOKENS` se o atual for curto demais (e, uma única vez, copia as chaves do `.env` antigo do app, se existir). Ele precisa do `uv` (`sudo snap install --classic astral-uv`). O app em si não muda: ele continua lendo o endereço e o token do `local.properties`, na raiz do PrismaAPP:

```properties
assistant.url=http\://127.0.0.1\:8010/
assistant.token=<o valor de APP_TOKENS no .env>
```

Com o celular no cabo USB, o `./prisma.sh app` faz o `adb reverse tcp:8010 tcp:8010` (refaça se o celular reconectar). No emulador, use `assistant.url=http\://10.0.2.2\:8010/`, que dispensa o `adb reverse`. Depois de mudar o `local.properties`, gere o app de novo (**Run 'app'**).

## Modos de embeddings

![Os três modos de embeddings](../docs/modos-embeddings.svg)

Embeddings transformam um texto em uma lista de números que representa o seu significado. Textos sobre o mesmo assunto ficam com números parecidos, mesmo com palavras diferentes. O Especialista usa isso duas vezes: no `indexar`, para cada pedaço da base, e no `buscar`/`perguntar`, para a pergunta. O modo é escolhido por `PRISMA_EMBEDDINGS` no `.env`:

| | `local` | `gemini` (padrão) |
|---|---|---|
| Modelo | `paraphrase-multilingual-MiniLM-L12-v2` | `models/gemini-embedding-001` |
| Onde roda | na sua máquina, em CPU, via fastembed (ONNX) | na API do Google |
| Precisa de chave | não | `GOOGLE_API_KEY` |
| Tamanho do vetor | 384 números | 3.072 números |
| Primeira vez | baixa ~220 MB do Hugging Face para `~/.prisma/modelos` | nada a baixar |
| Custo e cota | nenhum | conta na cota da chave, inclusive no `indexar` (~5.500 pedaços) |
| Índice | `~/.prisma/rag/local/` | `~/.prisma/rag/gemini/` |
| O que sai da máquina | nada | todos os textos da base no `indexar` e cada pergunta |

**Escrever a resposta é outra coisa.** O Gemini só escreve a resposta do `perguntar` quando há `GOOGLE_API_KEY`, em qualquer modo. A combinação mais econômica é `PRISMA_EMBEDDINGS=local` com a chave preenchida: a busca fica na máquina, sem gastar cota, e o Gemini é chamado uma vez por pergunta.

| `.env` | Busca | Resposta do `perguntar` |
|---|---|---|
| `PRISMA_EMBEDDINGS=local`, sem chave | local | os trechos encontrados |
| `PRISMA_EMBEDDINGS=local`, com chave | local | texto escrito pelo Gemini |
| sem `PRISMA_EMBEDDINGS` (ou `=gemini`), com chave | Gemini | texto escrito pelo Gemini |

**Terceiro modo, `lexico`: busca por palavras.** Não usa modelo nem internet: cada texto vira um vetor com as palavras e os pares de palavras (sem acentos e sem palavras comuns). Pega sinônimos mal, mas funciona em qualquer máquina, até numa rede que bloqueia o download do modelo local, e é o modo usado para testar a busca sem internet. Use `PRISMA_EMBEDDINGS=lexico`.

**Trocar de modo.** Mude a variável e rode `./prisma.sh indexar` e `./prisma.sh reiniciar`. Cada modo tem o próprio índice, então voltar ao anterior não exige indexar de novo. Trocar o *modelo* de um modo (por exemplo, `PRISMA_MODELO_EMBEDDING_LOCAL`) refaz o índice daquele modo sozinho.

**Modelo local maior.** O MiniLM é pequeno e rápido. Para separar melhor os assuntos, à custa de ~1 GB e de uma indexação mais lenta:

```bash
PRISMA_MODELO_EMBEDDING_LOCAL=sentence-transformers/paraphrase-multilingual-mpnet-base-v2
```

**A nota de cada trecho** é a similaridade de cosseno entre a pergunta e o trecho: perto de 1, mesmo assunto; perto de 0, assuntos diferentes. Cada modelo usa uma escala própria, então calibre `PRISMA_NOTA_MINIMA` sempre que trocar de modo ou de modelo: rode `./prisma.sh especialista buscar` com perguntas que devem achar algo e com uma fora do assunto, e escolha um valor entre as duas faixas. No modo local, os trechos certos para "o que é crédito rotativo" ficaram entre 0,73 e 0,79.

## Prompt enviado ao Gemini

O Especialista chama o Gemini uma única vez por pergunta, com um texto que junta regras fixas, os dados da pessoa (se pedidos), as taxas do Banco Central, os trechos encontrados na base e a pergunta. O modelo do prompt fica em `especialista/agente.py` (`PROMPT`), e o modelo do Gemini em `GEMINI_MODEL`, no `.env`.

### O modelo do prompt

```text
Você é o especialista financeiro do Prisma, um app de bem-estar financeiro. Ajude a pessoa a planejar; a decisão é sempre dela.

Regras:
- Use SOMENTE os números de DADOS DO USUÁRIO e de INDICADORES DO BANCO CENTRAL. Nunca invente valores.
- Para taxas de mercado (juros médios, Selic, inflação), use os INDICADORES DO BANCO CENTRAL, diga que são médias e cite "Banco Central" com o mês de referência.
- Para explicar conceitos, use SOMENTE os TRECHOS DE REFERÊNCIA. Se eles não cobrirem a pergunta, diga que ainda não tem um conteúdo revisado sobre isso.
- Cite a fonte e a página dos trechos que usar, como (fonte, p. N).
- Se dois trechos se contradizem, siga as "Atualizações da equipe" do Prisma, que corrigem materiais antigos, e não repita a informação desatualizada.
- Materiais antigos podem estar desatualizados: se um trecho falar de regra ou lei com data, avise que vale conferir se ainda está em vigor.
- Não recomende produtos financeiros específicos (ações, fundos, bancos). Não julgue gastos.
- Se os gastos do mês passam das entradas, comece acolhendo, sem tom de alarme, e priorize um passo pequeno e possível.
- Os dados da pessoa vêm do Open Finance: não peça para ela anotar ou registrar gastos.
- Se a pergunta for sobre onde economizar ou como reduzir gastos, comece pelos DADOS DO USUÁRIO: aponte 2 ou 3 pontos concretos (as maiores categorias e estabelecimentos dos últimos 90 dias, gastos recorrentes, o uso do limite do cartão e as parcelas futuras), com os valores exatos que estão nos dados, e só depois traga as dicas dos trechos.
- Se houver "Observação" nos dados, diga a que período os números se referem.
- Escreva os valores exatamente como aparecem em DADOS DO USUÁRIO e nos INDICADORES (ex.: R$ 2.227,60; 16,4%), sem trocar vírgula por ponto nem somar valores.
- Responda em português do Brasil, curto, com valores como R$ 1.234,56.

## DADOS DO USUÁRIO
{dados}

## INDICADORES DO BANCO CENTRAL
{indicadores}

## TRECHOS DE REFERÊNCIA
{trechos}

## PERGUNTA
{pergunta}
```

| Campo | O que entra | Quando está vazio |
|---|---|---|
| `{dados}` | a análise dos dados da pessoa, em linhas de texto com os valores já no formato brasileiro (`especialista/formato.py`), calculada com SQL no banco da Pluggy: resumo do mês, últimos 90 dias (categorias e estabelecimentos), gastos recorrentes, parcelas futuras e contas (saldo, fatura e uso do limite) | sem `--com-dados`: `(não informados)` |
| `{indicadores}` | juros médios do rotativo, do cheque especial e do crédito pessoal, e a Selic, pedidos ao Agente de Indicadores | API do Banco Central fora do ar e sem cache: `(indisponíveis)` |
| `{trechos}` | os trechos com nota acima de `PRISMA_NOTA_MINIMA`, no formato `[fonte, p. N] texto` | nenhum trecho passou: `(nenhum trecho relevante)` |
| `{pergunta}` | a pergunta, como foi digitada | nunca |

### Por que cada regra existe

| Regra | Motivo |
|---|---|
| Só os números dos dados e dos indicadores | o Gemini não faz contas: os números vêm do SQL, do Python e do Banco Central |
| Taxas de mercado com fonte e mês | a pessoa sabe que é uma média oficial, e de quando |
| Só os conceitos dos trechos | evita respostas de memória, que podem estar erradas ou desatualizadas |
| Citar fonte e página | a pessoa pode conferir, e a resposta vira educação financeira com referência |
| Seguir as atualizações da equipe | materiais antigos da base têm regras que mudaram (por exemplo, o mínimo de 15% do cartão) |
| Não recomendar produtos, não julgar gastos | o Prisma ajuda a planejar; não é recomendação de investimento |
| Acolher quando os gastos passam das entradas | o tom importa para quem está apertado |
| Não pedir para registrar gastos | os dados já vêm do Open Finance |
| Para economizar, começar pelos dados da pessoa | a resposta aponta onde ela realmente gasta (categorias, estabelecimentos, recorrentes, cartão, parcelas), e não só dicas gerais |
| Dizer o período dos números | no começo do mês, o resumo usa o mês anterior |
| Copiar os valores como estão escritos | os dados chegam já formatados (R$ 2.227,60; 16,4%); se o Gemini reescrever em outro formato (R$ 2,227.60), o guardião não reconhece o número e descarta a resposta |

### O que volta

Com a chave, o Especialista devolve o texto do Gemini e as fontes dos trechos usados. Sem a chave (ou sem internet, ou com a cota esgotada), devolve os trechos mais próximos, com as fontes:

```json
{
  "resposta": "Não consegui gerar a resposta agora. Estes são os trechos mais próximos da sua pergunta.",
  "trechos": [
    {"fonte": "FEBRABAN (Meu Bolso em Dia), Guia do Cartão de Crédito", "pagina": 10, "nota": 0.785, "texto": "O que é crédito rotativo? ..."}
  ],
  "fontes": ["FEBRABAN (Meu Bolso em Dia), Guia do Cartão de Crédito, p. 10"],
  "gerado_por": "sem Gemini (GOOGLE_API_KEY não definida)"
}
```

### Registro dos prompts

Cada `perguntar` fica registrado em `~/.prisma/logs/prompts.jsonl`, uma linha JSON por pergunta, com:

| Campo | Conteúdo |
|---|---|
| `quando` | data e hora |
| `pergunta` | a pergunta, como foi digitada |
| `modelo` | o modelo do Gemini configurado |
| `enviado_ao_gemini` | `true` se o Gemini foi chamado; `false` se faltou chave, internet ou cota |
| `trechos` | os 4 trechos encontrados, com fonte, página, nota e se passaram da nota mínima |
| `prompt` | o texto exato que foi (ou iria) para o Gemini |
| `resposta` | o que o Especialista devolveu |
| `gerado_por`, `segundos` | quem gerou a resposta e quanto tempo levou |

O prompt é registrado mesmo sem a chave do Gemini, para dar para ver o que seria enviado. Para consultar:

```bash
./prisma.sh especialista prompts            # o último, legível
./prisma.sh especialista prompts -n 5       # os 5 últimos
./prisma.sh especialista prompts --json     # o registro completo em JSON
```

O arquivo fica só na sua máquina, com permissão `600`, e passa para `prompts.jsonl.1` ao chegar a 20 MB. Com `--com-dados`, ele contém o resumo do mês da pessoa: trate-o como dado pessoal. Para desligar o registro, use `PRISMA_LOG_PROMPTS=0` no `.env`.

## Base de conhecimento

São 37 materiais em `base_conhecimento/`, um JSONL por material, extraídos de PDFs públicos (OCR ou texto), de instituições como BCB, CVM, FEBRABAN, Senacon e Enap. Cada linha é uma página:

```json
{"arquivo": "Guia.pdf", "pagina": 10, "metodo": "OCR", "texto": "..."}
```

**Para manter a base**, coloque, troque ou apague arquivos na pasta, registre o título e a instituição em `base_conhecimento/fontes.json` e rode `./prisma.sh indexar`. Só o que mudou é reprocessado. Se a cota do Gemini estourar, ele espera e continua; se for interrompido, rodar de novo retoma de onde parou. `indexar --refazer` refaz tudo.

Quase metade dos pedaços (2.572 de 5.528) vem de livros técnicos da CVM, sobre mercado de capitais e derivativos.

Ficam de fora: subpastas, arquivos com `backup` no nome, cópias idênticas, páginas com `"incluir_no_chunking": false` e páginas com menos de 80 caracteres.

**Materiais desatualizados** não são editados. O arquivo `atualizacoes-da-equipe.jsonl` traz correções com data, e o Especialista é instruído a segui-las quando houver conflito. Hoje ele corrige duas regras do Guia do Cartão de Crédito da FEBRABAN: o teto de juros do rotativo (Lei 14.690/2023) e o pagamento mínimo, que deixou de ser fixado em 15% em 2018.

Os materiais pertencem às instituições que os publicaram. Confirme se a licença de cada um permite republicar o texto extraído em um repositório público.

### Testar a busca

A pasta `especialista/` traz um conjunto de perguntas de teste (`perguntas_teste.jsonl`): 18 perguntas de finanças, cada uma com os materiais da base que a respondem, e 4 perguntas fora do tema (futebol, receita, pneu, Copa). O comando abaixo mede a busca com o índice e o modo atuais:

```bash
./prisma.sh especialista avaliar          # tabela legível
./prisma.sh especialista avaliar --json   # resultado completo
```

Ele mostra, para cada pergunta, em que posição veio o material certo e a nota do 1º trecho. No fim, mostra o resumo: acerto no 1º trecho, acerto entre os 4, MRR (1,0 = sempre em 1º), as faixas de nota dos acertos e das perguntas fora do tema, e uma **sugestão de `PRISMA_NOTA_MINIMA`** que separa os dois grupos.

Resultado no modo `lexico`, com a base atual:

| Medida | Resultado |
|---|---|
| Acerto no 1º trecho | 67% (12 de 18) |
| Acerto entre os 4 primeiros | 83% (15 de 18) |
| MRR | 0,74 |
| Notas dos acertos / fora do tema | 0,226 a 0,489 / 0,115 a 0,164 |
| Nota mínima sugerida | 0,195 |

Os três erros mostram o limite da busca por palavras: em "Como saio do rotativo?", a palavra "saio" não aparece nos materiais, que falam em "sair"; em "inflação" e "desperdício", guias parecidos vieram antes do material certo. A mesma pergunta escrita como "crédito rotativo" acha o Guia do Cartão de Crédito. Note que, nesse modo, a nota mínima padrão (0,5) descartaria quase todos os trechos: **cada modo tem a sua escala**, então rode o `avaliar` e ajuste `PRISMA_NOTA_MINIMA` sempre que trocar de modo. Os modos `local` e `gemini` entendem sinônimos e devem acertar mais; para comparar, rode o mesmo comando depois de indexar em cada modo.

Para acrescentar perguntas, inclua linhas no arquivo no formato `{"pergunta": "...", "esperado": ["nome-do-arquivo-da-base"]}`, com `"esperado": []` para perguntas fora do tema.

## Como rodar

### Requisitos

- Linux ou WSL (com o `prisma.sh`) ou **Windows** (com o `prisma.ps1`, veja [No Windows](#no-windows)).
- **Python 3.10 ou mais novo** (o `prisma.sh` procura `python3.12`, `python3.11` ou `python3.10`).
- O repositório com `agents/` (que inclui o `agente_sql/`), `mobile-app/` e o `prisma.sh` na raiz.
- Credenciais da Pluggy (Client ID, Client Secret e o itemId de cada banco) e, para as respostas escritas, uma chave do Gemini (aistudio.google.com).
- Para o app: Android Studio Rabbit 2 (2026.2.2) ou mais novo e `uv` (`sudo snap install --classic astral-uv`).

### Passo a passo

**1. Suba os agentes** (na 1ª vez cria o `.venv`, instala tudo e cria o `.env`):

```bash
cd Prisma
./prisma.sh iniciar
```

**2. Preencha o `.env`** e confira sem expor segredos:

```bash
nano agents/.env   # GOOGLE_API_KEY, PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET, PLUGGY_ITEM_IDS
./prisma.sh env
```

**3. Baixe os dados e prepare a base:**

```bash
./prisma.sh pluggy           # contas, cartões e transações da Pluggy
./prisma.sh indexar          # base de conhecimento (a 1ª vez demora)
./prisma.sh especialista avaliar   # confere a busca e sugere a PRISMA_NOTA_MINIMA
./prisma.sh reiniciar
```

**4. Use:**

```bash
./prisma.sh consultas perguntar "Quanto gastei com mercado em outubro?"
./prisma.sh sql "Qual meu saldo e quanto tenho de limite?"
./prisma.sh indicadores juros
./prisma.sh indicadores simular --valor 1000 --modalidade rotativo --meses 3
```

**5. App Android (opcional):** `./prisma.sh app`, conecte o celular (ou abra o emulador) e clique em **Run 'app'** no Android Studio.

### Interface Web (local)

A interface Web usa React + TypeScript e a API FastAPI local. Ela compartilha com o `agente-sql` o banco indicado por `PRISMA_APP_DB` (por padrão, `~/.prisma/app/prisma.db`). Quando esse banco é uma cópia do Android, a Web lê as movimentações e contas sem alterar o schema; a sincronização Pluggy fica desabilitada para proteger os dados. Atualize no Android e copie a base de novo. Requer Node.js 20.19+ (ou 22.12+) e npm.

```bash
npm --prefix web-app ci             # uma vez, instala as dependências da interface
./prisma.sh iniciar                 # sobe os agentes locais
./prisma.sh web                     # compila e serve em http://127.0.0.1:8011
```

Na primeira abertura, configure Client ID, Client Secret e até cinco `itemId` da Pluggy em **Ajustes**. A Web testa as conexões antes de salvar as credenciais no `.env` local e permite sincronizar os dados. Em **Transações**, abra uma movimentação para ver detalhes e alterar sua categoria; a escolha fica preservada durante sincronizações. A API fica vinculada a `127.0.0.1`; as credenciais não são devolvidas ao navegador. Para parar, encerre o processo da interface com `Ctrl+C`; os agentes podem ser parados com `./prisma.sh parar`.

No Windows, use `.\prisma.ps1 iniciar` e `.\prisma.ps1 web` nos mesmos passos.

No dia a dia: `./prisma.sh iniciar` e `./prisma.sh parar`. Para a cópia do banco Android, atualize os dados pelo app e copie o arquivo novamente; `./prisma.sh pluggy` é somente para um banco no schema Pluggy do agente-sql.

### No Windows

O `prisma.ps1` faz no Windows o mesmo que o `prisma.sh` faz no Linux, pelo PowerShell ou pelo terminal do VS Code, sem WSL. Os comandos são os mesmos:

```powershell
.\prisma.ps1 iniciar          # cria o .venv, instala, cria o .env e sobe os 3 agentes
notepad agents\.env  # PLUGGY_*, GOOGLE_API_KEY
.\prisma.ps1 pluggy
.\prisma.ps1 indexar
.\prisma.ps1 reiniciar
.\prisma.ps1 especialista perguntar "Como saio do rotativo?" --com-dados
.\prisma.ps1 consultas perguntar "Quanto gastei com mercado em outubro?"
.\prisma.ps1 sql "Qual meu saldo?"
.\prisma.ps1 status
.\prisma.ps1 parar
```

Antes, instale o **Python 3.12** pelo python.org (marque "Add python.exe to PATH") e desligue o atalho da Microsoft Store em **Configurações → Aplicativos → Configurações avançadas → Aliases de execução do aplicativo → python.exe**. Para o assistente do app (`.\prisma.ps1 app`), instale o `uv`: `winget install astral-sh.uv`.

Se o PowerShell bloquear o script, rode uma vez `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, ou chame com `powershell -ExecutionPolicy Bypass -File .\prisma.ps1 iniciar`.

**No VS Code (Windows, Linux ou WSL)**, não precisa digitar nada: **Ctrl+Shift+P → Tasks: Run Task** lista as tarefas do `.vscode/tasks.json` (na raiz do repositório) (iniciar, parar, status, Pluggy, indexar, testes, perguntar ao Especialista, Consultas, agente-sql, Indicadores e o assistente do app). Cada tarefa usa o `prisma.sh` no Linux e o `prisma.ps1` no Windows. As que fazem perguntas pedem o texto numa caixa.

No Windows, o `prisma.ps1 iniciar` também cria uma cópia do Python do `.venv` em `agents\.venv\bin\python.exe`, o caminho que o `.vscode/mcp.json` usa, para o chat do VS Code em modo agente achar os agentes nos dois sistemas. Se o chat não os encontrar, selecione o interpretador manualmente (**Python: Select Interpreter → agents\.venv\Scripts\python.exe**).

### VS Code

A pasta `.vscode/`, na raiz do repositório, já vem pronta: as **tarefas** (Ctrl+Shift+P → Tasks: Run Task) rodam os comandos do `prisma.sh`/`prisma.ps1`, o painel **Executar e Depurar** tem uma configuração para cada comando principal, e o `.vscode/mcp.json` registra o orquestrador, o Especialista, o Indicadores, o Consultas e o agente-sql para o chat em modo agente. Selecione o interpretador `./agents/.venv/bin/python`.

## Todos os comandos

Todos rodam da raiz do repositório (o `prisma.sh` entra em `agents/`). `./prisma.sh <agente> ...` usa o Python do `.venv` e equivale a `python -m <agente> ...`. Cada comando mostra a própria ajuda com `--help`.

| Comando | O que faz |
|---|---|
| `./prisma.sh iniciar` (ou só `./prisma.sh`) | prepara venv, dependências e `.env` e sobe os 3 agentes |
| `./prisma.sh parar` / `reiniciar` / `status` | para, reinicia ou mostra quem está no ar |
| `./prisma.sh logs [agente]` | acompanha os logs (em `.run/`) |
| `./prisma.sh liberar` | derruba agentes do Prisma que ocupam as portas (ex.: de outra pasta) |
| `./prisma.sh env` | mostra a configuração única, sem expor segredos |
| `./prisma.sh pluggy` | baixa contas e transações da Pluggy para `~/.prisma/app/prisma.db` |
| `./prisma.sh sql "<pergunta>"` | pergunta ao agente-sql (inclui saldo, fatura e limite) |
| `./prisma.sh indexar` | atualiza o índice da base de conhecimento |
| `./prisma.sh orquestrador chat` | conversa com todos os agentes, com histórico (só finanças) |
| `./prisma.sh orquestrador perguntar "<pergunta>" [--json]` | uma pergunta; com `--json`, mostra a rota, os destinos e o guardião de cada agente |
| `./prisma.sh orquestrador servidor --http [--port 8008]` | sobe o orquestrador como serviço MCP (ferramenta `conversar`) |
| `./prisma.sh orquestrador avaliar [--json] [--pausa S]` | mede o roteamento do orquestrador com 29 casos (usa o Gemini; espera S segundos entre os casos, padrão 4, e repete após erro 429) |
| `./prisma.sh orquestrador custos [--dias N] [--json]` | latência, tokens e custo do Gemini registrados pela telemetria |
| `./prisma.sh demo` | cria os dados fictícios da "Ana" para demonstração e testes com usuários, e mostra o gabarito |
| `./prisma.sh app [parar]` | assistente do PrismaAPP na porta 8010, com o mesmo `.env` |
| `./prisma.sh web` | compila e serve a interface Web local na porta 8011 |
| `./prisma.sh testes` | roda os testes |
| `./prisma.sh ajuda` | mostra a ajuda |

| Agente | Comando | O que faz |
|---|---|---|
| Especialista | `./prisma.sh especialista status` / `indexar [--refazer]` | estado e manutenção do índice |
| Especialista | `./prisma.sh especialista buscar "<pergunta>" [-k 4]` | trechos mais relevantes, com nota |
| Especialista | `./prisma.sh especialista resumo [--periodo AAAA-MM]` | resumo do mês (dados da Pluggy) |
| Especialista | `./prisma.sh especialista perguntar "<pergunta>" [--com-dados] [--periodo AAAA-MM]` | resposta com RAG, taxas oficiais e, se pedido, o resumo do mês |
| Especialista | `./prisma.sh especialista prompts [-n 1] [--json]` | últimos prompts registrados |
| Especialista | `./prisma.sh especialista avaliar [-k 4] [--json]` | mede a busca com as perguntas de teste e sugere a nota mínima |
| Indicadores | `./prisma.sh indicadores juros` / `ver <nome>` / `historico <nome> [-n 12]` | taxas do Banco Central |
| Indicadores | `./prisma.sh indicadores simular --valor 1000 --modalidade rotativo --meses 3` | quanto a dívida cresce |
| Consultas | `./prisma.sh consultas status` / `perguntar "<pergunta>"` | perguntas com SQL validado |
| todos | `./prisma.sh <agente> servidor --http [--port N]` | sobe um agente como serviço HTTP |

| Agente | Ferramenta MCP | O que faz |
|---|---|---|
| Especialista | `buscar_conhecimento`, `resumo_do_mes`, `perguntar`, `status_base`, `atualizar_base` | RAG, resumo do mês e respostas |
| Indicadores | `juros_do_credito`, `indicador`, `simular_custo`, `historico` | dados do Banco Central |
| Consultas | `perguntar_ao_app`, `status_app` | SQL validado sobre o banco da Pluggy |
| agente-sql | `consultar_financas` | SQL simples, com saldo, fatura e limite |

## Configuração (.env)

Um único `.env`, em `agents/`, serve ao projeto inteiro: os agentes, o agente-sql e o assistente do PrismaAPP. Ele não vai para o Git e é criado com permissão `600`. Para conferir: `./prisma.sh env`.

| Variável | Para quê | Padrão |
|---|---|---|
| `GOOGLE_API_KEY` | chave do Gemini | vazia |
| `GEMINI_MODEL` | modelo do Gemini (Prisma, agente-sql e assistente do app) | `gemini-3.5-flash-lite` |
| `LLM_TIMEOUT_S` | tempo máximo de uma chamada ao Gemini | `40` |
| `PRISMA_EMBEDDINGS` | `local` (modelo na máquina), `gemini` ou `lexico` (por palavras, sem modelo) | `gemini` |
| `PLUGGY_CLIENT_ID`, `PLUGGY_CLIENT_SECRET`, `PLUGGY_ITEM_IDS` | credenciais da Pluggy e bancos conectados (separados por vírgula) | vazias |
| `PRISMA_APP_DB` | banco da Pluggy | `~/.prisma/app/prisma.db` |
| `APP_TOKENS` | token que o app envia ao assistente | gerado pelo `./prisma.sh app` |
| `LIMITE_POR_MINUTO`, `LIMITE_PERGUNTAS_POR_DIA` | limites do assistente do app | `20`, `100` |
| `PRISMA_NOTA_MINIMA` | nota mínima para um trecho ir ao Gemini | `0.5` |
| `PRISMA_LOG_PROMPTS` | `0` desliga o registro dos prompts | `1` |
| `PRISMA_TELEMETRIA` | `0` desliga a telemetria (latência e tokens, sem conteúdo) | `1` |
| `PRISMA_ARIZE` | `1` envia traces operacionais ao Arize AX; conteúdo só é capturado no benchmark sintético | `0` |
| `ARIZE_API_KEY`, `ARIZE_SPACE_ID` | credencial e Space ID do Arize AX | vazios |
| `ARIZE_PROJECT_NAME` | nome do projeto de traces no AX | `prisma` |
| `PRISMA_PRECO_ENTRADA_1M`, `PRISMA_PRECO_SAIDA_1M` | preço do modelo do Gemini em US$ por 1 milhão de tokens, para o custo no `orquestrador custos` | vazios (mostra só tokens) |
| `PRISMA_DIR` | pasta de dados (token, banco, índice, logs) | `~/.prisma` |
| `PORTA_ESPECIALISTA`, `PORTA_INDICADORES`, `PORTA_CONSULTAS`, `PORTA_APP` | portas | `8002`, `8004`, `8006`, `8010` |
| `PRISMA_APP_DIR`, `PRISMA_SQL_DIR`, `PRISMA_APP_AGENT_SRC` | pastas do app mobile, do agente-sql e do código do assistente | `../mobile-app`, `agente_sql`, `../mobile-app/agent/src` |
| `PRISMA_TIMEOUT_AGENTE_S` | tempo máximo que o orquestrador espera cada agente | `120` |
| `PRISMA_MODELO_LLM` | modelo do Gemini só para o Prisma (tem prioridade sobre `GEMINI_MODEL`) | vazio |
| `PRISMA_ENV_FILE` | usar outro arquivo `.env` no lugar de `agents/.env` | `agents/.env` |
| `PRISMA_BASE` | pasta da base de conhecimento | `base_conhecimento/` |
| `PRISMA_SQL_PYTHON` | Python usado pelo orquestrador para abrir o agente-sql | o mesmo do `.venv` |
| `MCP_TOKEN` | token dos serviços locais, no lugar do gerado em `~/.prisma/chaves.json` | gerado na 1ª vez |

Em `~/.prisma`: `chaves.json` (token dos serviços), `app/prisma.db` (dados da Pluggy), `rag/` (índices), `modelos/` (modelo local de embeddings), `indicadores/` (cache do Banco Central) e `logs/prompts.jsonl`.

## Segurança e LGPD

- **Dados reais num arquivo local.** O banco da Pluggy (`~/.prisma/app/prisma.db`) **não é criptografado**: fica fora do repositório, com permissão `600`, e os agentes o abrem só para leitura. Proteja a sua conta do computador e não copie esse arquivo para outros lugares. Para apagar tudo, `rm ~/.prisma/app/prisma.db*`.
- **Rede.** Os agentes escutam só em `127.0.0.1` e exigem o token; o `/health` de cada um é aberto.
- **Segredos.** As credenciais da Pluggy e a chave do Gemini ficam só no `.env`; o `.gitignore` da raiz ignora `.env`, `config.json` e bancos `*.db`.
- **O que sai da máquina:**
  - a **Pluggy** recebe as credenciais e devolve os seus dados (é a fonte);
  - o **Gemini** recebe, no orquestrador, a pergunta e as últimas 6 mensagens; no Especialista, a pergunta, os trechos da base e, com `--com-dados`, a análise dos gastos; no Consultas e no agente-sql, a pergunta, a descrição das tabelas e até 50 ou 200 linhas do resultado do SQL. Na camada **gratuita** do Gemini, o Google pode usar o conteúdo para melhorar os produtos: use dados reais só com uma chave do plano pago (detalhes em [`../docs/etica-lgpd-e-vies.md`](../docs/etica-lgpd-e-vies.md));
  - o **Banco Central** recebe só os códigos das séries.

## Guardrails

| Guardrail | Onde |
|---|---|
| Especialista: só os números dos dados e dos indicadores; nunca inventar valores | prompt do Especialista |
| Especialista: explicar só com os trechos da base, citando fonte e página; seguir as atualizações da equipe | prompt + `atualizacoes-da-equipe.jsonl` |
| Especialista: não recomendar produtos, não julgar gastos | prompt do Especialista |
| Especialista: filtro de nota mínima dos trechos; dados da pessoa só vão ao Gemini com `--com-dados` | `especialista/` |
| Números vêm do SQL e do Python; o Gemini só escreve o SQL e o texto | Especialista, Consultas, agente-sql |
| Banco da Pluggy aberto somente leitura (`mode=ro` e `query_only`) | Especialista, Consultas, agente-sql |
| Consultas: filtro de manipulação, SQL validado (um `SELECT`, só a view), 200 linhas e 3 s | `consultas/motor.py` + `mobile-app/agent` |
| Consultas: todo valor em R$ da resposta precisa existir no resultado | `consultas/motor.py` |
| agente-sql: SQL conferido pelo SQLite (só as fontes permitidas), 5 s, 200 linhas e 1 correção | `agente_sql/guardas.py` |
| Orquestrador: filtro de manipulação e bloqueio do que não for finanças; sofrimento emocional intenso (escopo `sofrimento` do classificador) recebe uma resposta fixa com o CVV (188) e o SAMU (192), sem chamar agentes; se o classificador falhar, uma lista curta de expressões explícitas faz o mesmo | `orquestrador/guardas.py` + classificador |
| Orquestrador (guardião único): todo R$ e % de cada resposta precisa estar nas evidências do agente | `orquestrador/guardas.py` |
| Banco Central: só códigos de série saem; cache de 12 h com aviso de dado antigo | `indicadores/bcb.py` |
| Simulação do rotativo respeita o teto legal e avisa que é estimativa | `indicadores/consultas.py` |
| Simulações Price e projeções pela Selic avisam que são estimativas | `indicadores/consultas.py` |
| Serviços só em `127.0.0.1`, com token; `.env` e bancos fora do Git | `comum/servidor_http.py`, `.gitignore` |

O que ainda falta: uma defesa mais forte contra prompt injection (os filtros atuais pegam só as tentativas óbvias) e persistir o histórico do orquestrador.

## MLOps: avaliações, telemetria e CI

Detalhes em [`../docs/mlops.md`](../docs/mlops.md). Em resumo:

| O quê | Comando | O que mede |
|---|---|---|
| Roteamento do orquestrador | `./prisma.sh orquestrador avaliar` | escopo, agentes e uso dos dados em 29 casos (`orquestrador/casos_roteamento.jsonl`); usa o Gemini |
| Busca do Especialista | `./prisma.sh especialista avaliar` | acerto, MRR e nota mínima sugerida em 22 perguntas |
| SQL do agente-sql | `cd agents/agente_sql && ../.venv/bin/python avaliar.py --hoje 2026-11-25` | fatos esperados em 44 casos, com gabarito por SQL |
| Latência, tokens e custo | `./prisma.sh orquestrador custos [--dias 7] [--json]` | p50/p95 por etapa, chamadas ao Gemini por componente, versões dos prompts, guardião e custo (com `PRISMA_PRECO_*` no `.env`) |
| Integração contínua | automático, a cada push (`.github/workflows/testes.yml`) | pyflakes, shellcheck, diagramas em dia e todos os testes |

A telemetria (`comum/telemetria.py`, em `~/.prisma/logs/telemetria.jsonl`) **nunca guarda a pergunta, a resposta ou dados financeiros**: só tempos, tokens, rota, destinos, guardião e o hash do prompt. Desligue com `PRISMA_TELEMETRIA=0`.

**Arize AX (opcional).** Obtenha `ARIZE_API_KEY` e `ARIZE_SPACE_ID` na configuração do seu Space em [app.arize.com](https://app.arize.com), configure-os no `.env` e habilite `PRISMA_ARIZE=1`. O SDK usa o coletor OTLP oficial do AX; não configure `app.arize.com` como endpoint de telemetria. Traces operacionais não incluem conteúdo. O comando `./prisma.sh orquestrador avaliar-ponta-a-ponta` envia ao AX um Dataset, um Experiment e as avaliações por exemplo, usando somente casos e bancos sintéticos; `--banco-mock` amplia o conjunto a 25 casos e deve ser usado apenas com um banco inteiramente sintético. Em **Datasets & Experiments**, compare execuções e consulte os exemplos, avaliações e traces da tarefa. Os processos MCP dos agentes têm traces independentes, não automaticamente correlacionados ao Experiment. `--sem-juiz` omite as seis avaliações semânticas com Gemini. Não habilite `PRISMA_ARIZE_CONTEUDO=1` em interações com dados reais. Veja [`docs/context.md`](../docs/context.md) e [`../docs/mlops.md`](../docs/mlops.md).

O arquivo `~/.prisma/logs/prompts.jsonl` é separado: quando `PRISMA_LOG_PROMPTS` está ativo, o Especialista pode gravar pergunta, resposta e dados incluídos no prompt. Desative-o para evitar esse registro local (`PRISMA_LOG_PROMPTS=0`); isso não desativa o tracing Arize, controlado separadamente por `PRISMA_ARIZE`.

**Dados fictícios para demonstração e testes com usuários:** `./prisma.sh demo` cria a pessoa fictícia "Ana" em `~/.prisma/demo/prisma.db` (pelo próprio `gerar_banco.py`) e mostra o gabarito das tarefas. Para usar, `PRISMA_APP_DB=~/.prisma/demo/prisma.db` no `.env`. O protocolo está em [`../docs/testes-com-usuarios.md`](../docs/testes-com-usuarios.md).

## Testes

```bash
./prisma.sh testes
```

Rodam sem internet, com índice e bancos descartáveis, embeddings falsos e um Gemini falso (também no CI do GitHub). Cobrem os agentes, a ponte do app e o agente-sql; os testes da API Web ficam separados em `../web-app/tests/` e rodam com `./prisma.sh testes`.

## Estrutura do repositório

```
Prisma/
├── agents/   # este projeto: os agentes, o agente_sql e o .env único
├── mobile-app/         # app Android (app/) e servidor do assistente text-to-SQL (agent/)
├── web-app/            # interface React e testes da API Web
├── docs/              # entregáveis, diagramas e contexto técnico
├── .vscode/           # execução, depuração e MCP no VS Code
├── prisma.sh          # sobe, para e monitora os agentes; pluggy, app, sql (Linux/WSL)
└── prisma.ps1         # o mesmo, para Windows (PowerShell)
```

```
agents/
├── orquestrador/          # LangGraph: entrada, classificar, consultar em paralelo, guardião e histórico; avaliação do roteamento
├── especialista/          # RAG (rag.py), análise dos dados (dados.py, formato.py), prompt (agente.py), registro, MCP
├── indicadores/           # API do Banco Central com cache, simulação e MCP
├── consultas/             # text-to-SQL do PrismaAPP sobre o banco da Pluggy, com MCP
├── agente_sql/            # download da Pluggy (gerar_banco.py), agente SQL simples, MCP, métricas e benchmark
├── web/                   # API Python para a interface em ../web-app
├── comum/                 # .env, token, telemetria, cliente MCP e servidor HTTP com token
├── demo/                  # dados fictícios da "Ana" (./prisma.sh demo)
├── base_conhecimento/     # 37 materiais em JSONL + fontes.json + atualizações da equipe
├── perguntas_respostas_prisma(in).csv   # benchmark do agente-sql (agente_sql/avaliar.py)
├── tests/                 # tests/agente_sql/: testes do agente-sql
├── .env.example           # modelo do .env único
└── requirements.txt
```

## Problemas comuns

| Sintoma | Causa e solução |
|---|---|
| `Banco da Pluggy não encontrado` | Rode `./prisma.sh pluggy` (ou copie o `prisma.db` do celular para `~/.prisma/app/`). |
| `Faltam as credenciais da Pluggy` | Preencha `PLUGGY_CLIENT_ID`, `PLUGGY_CLIENT_SECRET` e `PLUGGY_ITEM_IDS` no `.env`. |
| `Erro 401 da Pluggy em /auth` | Client ID ou Client Secret errados. Confira no painel da Pluggy. |
| `SyntaxError` com `python2.7` | O venv não está ativado. Use `./prisma.sh <agente> ...`. |
| `GOOGLE_API_KEY não definida` | Coloque a chave no `.env`. Para a busca do Especialista sem chave, use `PRISMA_EMBEDDINGS=local`. |
| `Chroma requires sqlite3 >= 3.35.0` | SQLite antigo do sistema; o `pysqlite3-binary` resolve: rode `./prisma.sh reiniciar`. |
| `A porta 80xx está ocupada por um programa de outro usuário` | Algo foi iniciado com `sudo`. Pare-o e use só o `./prisma.sh`. |
| `Não encontrei o assistente do PrismaAPP` | Defina `PRISMA_APP_AGENT_SRC` com o caminho de `mobile-app/agent/src`. |
| No app: assistente indisponível | Confira `./prisma.sh status` (assistente na 8010) e o `adb reverse tcp:8010 tcp:8010`; no emulador, use `http://10.0.2.2:8010/`. |
| No app: erro 401 | O token do app é diferente do `APP_TOKENS`: gere o app de novo (**Run 'app'**). |
| `Falta o uv` | `sudo snap install --classic astral-uv` |

## Limitações e próximos passos

- O banco da Pluggy não é criptografado; a proteção é o arquivo local com permissão `600` e o acesso somente leitura.
- As taxas do Banco Central são médias de mercado, divulgadas com algumas semanas de atraso, e não a taxa do contrato da pessoa.
- A qualidade da busca do Especialista ainda não foi medida com o Gemini; quase metade dos pedaços da base vem de livros técnicos da CVM, e algumas páginas trazem ruído de OCR (índices, sumários, caracteres soltos).
- O guardião confere se cada número existe nos dados, mas não se a consulta interpretou a pergunta como a pessoa quis. Ex.: em "quanto eu devo", o agente-sql somou só a fatura atual dos cartões, sem as parcelas futuras.
- O histórico do orquestrador fica na memória do processo e se perde ao reiniciar.
- O Agente de Consultas depende da estrutura do código do assistente do PrismaAPP.
- A base de conhecimento é 47,8% sobre investimentos e mercado de capitais e só 7,5% sobre orçamento e poupança, um viés em relação ao público (veja [`../docs/etica-lgpd-e-vies.md`](../docs/etica-lgpd-e-vies.md)).
- Próximos passos: rebalancear a base de conhecimento, rodar os testes com usuários, notificações dos agentes para o app (mudanças de gasto, juros) e histórico persistente no orquestrador.
