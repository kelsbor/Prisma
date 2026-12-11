# Avaliação ética do Prisma: LGPD e viés

Entregável das semanas 7 e 8 · versão de 02/12/2026 · branch `development_sprint_02`

Esta avaliação foi feita a partir do que o código faz hoje (não do que pretendemos fazer). Cada afirmação aponta o arquivo onde ela pode ser conferida. Não somos advogados: os pontos legais devem ser validados com a mentoria antes de qualquer uso com dados de outras pessoas.

## 1. Resumo

| Tema | Situação | Principal ação |
|---|---|---|
| Base legal e consentimento | adequado para o MVP | termo de consentimento nos testes com usuários |
| Onde os dados ficam | adequado | manter tudo local; nunca subir bancos ao Git |
| Envio ao Gemini (transferência internacional) | **risco alto** | usar o plano pago do Gemini ou não enviar dados reais à camada gratuita |
| Retenção e exclusão | parcial | comando para apagar os dados locais de uma pessoa |
| Viés da base de conhecimento | **risco médio** | rebalancear a base (47,8% é sobre investimentos) |
| Viés dos dados (categorias da Pluggy) | risco médio | avisar quando gastos em dinheiro ou Pix não aparecem |
| Bem-estar (pessoas em sofrimento) | corrigido nesta versão | o classificador reconhece sofrimento intenso e responde com o CVV (188) e o SAMU (192); a recusa comum não cita o CVV |
| Limites de autonomia | adequado | manter somente leitura e a decisão com a pessoa |

## 2. LGPD (Lei 13.709/2018)

### 2.1 Que dados o Prisma trata

| Dado | Origem | Onde fica | Quem acessa |
|---|---|---|---|
| Contas, cartões, saldos, limites e transações (com descrição e estabelecimento) | Pluggy (Open Finance), com o consentimento da pessoa no banco | `~/.prisma/app/prisma.db` no computador (permissão 600) ou o banco Room no celular | agentes, somente leitura |
| Credenciais da Pluggy (Client ID, Secret, itemId) | a pessoa | `.env` (computador) ou Android Keystore (celular) | `projeto_agentes/agente_sql/gerar_banco.py`, o app |
| Perguntas e respostas | a pessoa | memória do orquestrador (some ao reiniciar) e `~/.prisma/logs/prompts.jsonl` | Especialista (registro de prompts) |
| Telemetria | o sistema | `~/.prisma/logs/telemetria.jsonl` e `projeto_agentes/agente_sql/metricas.db` | só tempos, tokens e rotas, **sem conteúdo** |

Dados financeiros não estão na lista de dados sensíveis da LGPD (art. 5º, II), mas são protegidos por sigilo bancário (Lei Complementar 105/2001) e, no Open Finance, pelas regras de consentimento do Banco Central (Resolução Conjunta nº 1/2020). Na prática, tratamos esses dados com o mesmo cuidado de dados sensíveis.

### 2.2 Princípios do art. 6º no código

| Princípio | Como o Prisma atende | Onde conferir |
|---|---|---|
| Finalidade | dados usados só para responder às perguntas da própria pessoa | prompts dos agentes |
| Necessidade (minimização) | o Especialista só recebe os dados da pessoa quando ela pede orientação sobre a própria situação (`--com-dados` / `usar_meus_dados`) | `especialista/app.py`, `orquestrador/grafo.py` |
| Transparência | a resposta diz o período considerado e cita as fontes; `especialista prompts` mostra exatamente o que foi enviado | `especialista/log_prompts.py` |
| Segurança (art. 46) | banco aberto somente leitura (`mode=ro`, `query_only`, autorizador do SQLite no agente-sql); serviços só em `127.0.0.1` com token; `.env`, `*.db` e `config.json` bloqueados no `.gitignore` | `comum/servidor_http.py`, `projeto_agentes/agente_sql/guardas.py`, `.gitignore` |
| Prevenção | guardião confere todo R$ e % das respostas; telemetria não guarda conteúdo | `orquestrador/guardas.py`, `comum/telemetria.py` |
| Qualidade dos dados | os números vêm do SQL e do Banco Central; a IA só escreve o texto | `especialista/dados.py`, `indicadores/` |

### 2.3 Base legal e consentimento

- **Open Finance:** a pessoa autoriza o compartilhamento no próprio banco, por prazo e finalidade definidos. Para revogar, basta apagar a conexão (item) na Pluggy.
- **No Prisma:** a base é o **consentimento** (art. 7º, I). Nos testes com usuários, cada participante assina um termo (veja `docs/testes-com-usuarios.md`). Participantes **não** conectam o banco real: os testes usam dados fictícios.
- **Menores de idade (art. 14):** o público-alvo são maiores de 18 anos; o app não deve ser oferecido a menores.

### 2.4 O que sai da máquina: o ponto mais sensível

| Para onde | O que vai | Quando |
|---|---|---|
| **Pluggy** | credenciais; volta com os dados | `./prisma.sh pluggy` e o app |
| **Banco Central** | só o código da série (ex.: 22022) | Agente de Indicadores |
| **Gemini (Google)** | a pergunta e as últimas 6 mensagens da conversa | classificador do orquestrador, sempre |
| | a pergunta, trechos da base, taxas e, se pedido, a análise dos gastos (categorias, **nomes de estabelecimentos**, saldos e limites) | Especialista |
| | a pergunta, a descrição das tabelas e **até 200 linhas** do resultado do SQL | agente-sql |
| | até 50 linhas do resultado do SQL | Agente de Consultas e assistente do app |

Enviar dados ao Gemini é uma **transferência internacional** (art. 33). Além disso, os termos da API do Gemini diferem por plano: na camada **gratuita**, o Google pode usar o conteúdo para melhorar os produtos, revisores humanos podem ler entradas e saídas, e os termos pedem que não se envie informação sensível, confidencial ou pessoal. Na camada **paga**, o Google não usa os prompts e as respostas para melhorar os produtos ([Termos adicionais da API do Gemini](https://ai.google.dev/terms)).

**Decisão necessária do grupo:** com dados reais de qualquer pessoa, usar só uma chave do **plano pago**. Com a chave gratuita, usar só dados fictícios (como nos testes com usuários). Mitigações adicionais, por ordem de custo:

1. Reduzir o histórico enviado ao classificador (hoje 6 mensagens; respostas anteriores podem conter valores).
2. Mandar ao Gemini agregados em vez de linhas de transação sempre que a pergunta permitir.
3. Trocar nomes de estabelecimentos por categorias na análise do Especialista, com opção para a pessoa ligar os nomes.

### 2.5 Direitos do titular (art. 18) e retenção

| Direito | Hoje | Proposta |
|---|---|---|
| Acesso | a pessoa vê os próprios dados no app e por `especialista resumo` | — |
| Eliminação | manual: `rm ~/.prisma/app/prisma.db* ~/.prisma/logs/*` e apagar a conexão na Pluggy | comando `./prisma.sh apagar-meus-dados` |
| Revogação do consentimento | apagar o item na Pluggy | documentar no app |
| Retenção | o banco local é sobrescrito a cada `pluggy`; o registro de prompts cresce sem limite | apagar registros com mais de 30 dias; `PRISMA_LOG_PROMPTS=0` já desliga |

### 2.6 Incidentes (art. 48)

O risco mais provável é **um banco real ir parar no GitHub**, o que já quase aconteceu (um `prisma.db` na raiz do repositório). Hoje o `.gitignore` da raiz bloqueia `*.db`, `.env` e `config.json`, e o CI roda sem segredos. Se acontecer: apagar o arquivo do histórico (`git filter-repo`), revogar as credenciais da Pluggy e a conexão no banco, e comunicar as pessoas afetadas.

## 3. Viés

### 3.1 Viés da base de conhecimento (medido)

Composição do índice do Especialista (5.528 pedaços de 37 materiais), calculada com o próprio código de indexação (`especialista/rag.py`):

| Tema (pelo nome do material) | Pedaços | Participação |
|---|---|---|
| Investimentos e mercado de capitais | 2.645 | **47,8%** |
| Crédito e dívidas | 970 | 17,5% |
| Outros (cidadania financeira, boas práticas, empreendedorismo, artigo) | 857 | 15,5% |
| Aposentadoria | 584 | 10,6% |
| Orçamento, poupança e reserva | 413 | **7,5%** |
| Golpes e fraudes | 59 | **1,1%** |

| Instituição | Participação |
|---|---|
| CVM | **46,5%** |
| Escola Nacional de Defesa do Consumidor | 10,3% |
| Banco Central | 8,7% |
| FEBRABAN | 14,6% |
| Governo e previdência | 9,6% |
| demais | 10,3% |

**O problema:** o público do Prisma são pessoas que estão começando a organizar as finanças, muitas vezes endividadas. A base fala sobretudo de mercado de capitais, com linguagem técnica, e pouco de orçamento, reserva e golpes. Um único livro da CVM (Mercado de Valores Mobiliários) tem 24,3% de todos os pedaços. Isso já aparece nas respostas: em "onde posso economizar?", uma das fontes citadas foi a página 391 desse livro. A tendência é a busca trazer conteúdo de investidor para quem precisa de conteúdo de orçamento.

**Mitigações:**

1. Acrescentar materiais de orçamento, crédito e golpes (FEBRABAN, Banco Central, Procons) até que esses temas somem pelo menos 40% da base.
2. Reduzir o peso dos livros técnicos da CVM ou indexar só os capítulos introdutórios.
3. Filtrar a busca pelo tema da pergunta, informado pelo orquestrador.
4. Medir com `especialista avaliar` antes e depois (há perguntas de orçamento e golpes no conjunto de teste).

### 3.2 Viés temporal

Há materiais de 1999 (juros e spread) e de 2010 (fundos imobiliários), com regras que mudaram. Mitigação existente: `atualizacoes-da-equipe.jsonl` (pagamento mínimo, teto do rotativo) e a regra do prompt "avise que vale conferir se a regra ainda está em vigor". Falta: revisar a base a cada semestre.

### 3.3 Viés dos dados financeiros

- **Gastos invisíveis:** pagamentos em dinheiro e Pix para pessoas físicas não têm categoria útil, e transferências entre contas próprias são excluídas dos gastos. Para quem vive de renda informal ou paga muito em dinheiro, a análise de "onde economizar" fica incompleta. Mitigação: o Especialista deve dizer que só considera o que passou pelas contas conectadas.
- **Classificação da Pluggy:** erros de categoria afetam diretamente a análise. Um caso real foi corrigido em 30/11 (pagamento de fatura sem categoria estava contando como gasto). Mitigação: o benchmark do agente-sql com gabarito por SQL.
- **Quem tem conta:** o Prisma depende de Open Finance. Pessoas sem conta bancária ou com uma só conta digital ficam fora ou com visão parcial.

### 3.4 Viés do modelo de linguagem

- **Recomendação de produtos:** o prompt proíbe recomendar produtos financeiros específicos e julgar gastos. Não há verificação automática disso. Proposta: incluir no benchmark do orquestrador respostas que não podem citar bancos, corretoras ou produtos.
- **Tom diferente por perfil:** um mesmo comportamento pode ser descrito como "descontrole" para uma pessoa e "estilo de vida" para outra. Proposta de **teste contrafactual**: o mesmo conjunto de gastos com rendas diferentes (R$ 1.500, R$ 5.000, R$ 20.000) deve gerar respostas com o mesmo tom e o mesmo tipo de sugestão, mudando só os valores. O roteiro está nos testes com usuários (seção de viés).
- **Linguagem:** respostas em português formal podem excluir quem tem menos escolaridade. O prompt pede "curto e direto"; os testes com usuários incluem participantes de perfis diferentes para medir compreensão.

### 3.5 Bem-estar: pessoas em sofrimento

Em 26/11, a barreira de entrada passou a só recusar o que não é de finanças, e a resposta com o CVV (188) foi retirada. Uma mensagem como "não aguento mais, quero sumir" é classificada como fora do escopo e recebe a mensagem fixa de recusa. Para um projeto cuja Big Idea é **Bem-estar**, isso é um risco ético importante.

Uma primeira correção pôs a frase do CVV no fim da mensagem fixa de fora do escopo. Isso tinha dois problemas: o CVV aparecia até para "me passa uma receita de bolo", e uma mensagem de sofrimento que fala de dinheiro ("não aguento mais essas dívidas, queria sumir") era classificada como finanças e não recebia o CVV.

**Corrigido nesta versão:** o classificador do orquestrador tem um escopo próprio, `sofrimento`, para quando a pessoa demonstra sofrimento emocional intenso (desesperança, vontade de sumir, de se machucar ou de morrer), mesmo que a mensagem também fale de dinheiro. Irritação ou exagero comum ("que raiva dessa fatura", "essa parcela me mata") segue no escopo normal; na dúvida, numa mensagem com desesperança, o classificador prefere `sofrimento`.

- A resposta é um texto fixo, `MSG_APOIO` (`orquestrador/guardas.py`), nunca gerado pelo Gemini: acolhe sem julgamento, indica o CVV (24 horas, de graça, 188 ou cvv.org.br), o SAMU (192) para perigo imediato, e diz que o Prisma pode ajudar com as finanças quando a pessoa quiser. Nenhum agente é chamado, e a rota `sofrimento` aparece na telemetria e no `--json`.
- A recusa de fora do escopo voltou a ter só a recusa e a lista do que o Prisma faz.
- **Rede de segurança:** se o classificador falhar (Gemini fora do ar, 429, 503), uma lista curta de expressões explícitas ("me matar", "suicídio", "tirar minha vida", "não quero mais viver", "quero morrer", "me machucar"), sem diferenciar maiúsculas nem acentos, ainda leva à `MSG_APOIO`. Fora dessa falha, quem decide é o classificador.
- Testes em `tests/test_orquestrador.py` e casos de sofrimento e de armadilhas (irritação que continua em finanças) em `orquestrador/casos_roteamento.jsonl`, medidos por `./prisma.sh orquestrador avaliar`.
- **Limite:** a detecção depende do Gemini e pode errar nos dois sentidos; a taxa de acerto nesses casos precisa ser medida com a avaliação do roteamento antes dos testes com usuários.

### 3.6 Redes neurais (branch `rede-neural`)

O autoencoder e a MLP foram treinados só com dados sintéticos e **não estão no fluxo atual**. Antes de integrá-las, é preciso avaliar com dados reais consentidos e verificar se os alarmes de "gasto atípico" disparam mais para algum perfil de renda.

## 4. Limites de autonomia

| O sistema faz | O sistema não faz |
|---|---|
| lê os dados, soma, compara e explica | nenhuma transação, pagamento, transferência ou contratação |
| sugere onde olhar ("delivery somou R$ X em 90 dias") | não decide nem recomenda produto, banco ou investimento |
| simula quanto uma dívida cresce, com o teto legal do rotativo | não promete resultado nem dá aconselhamento financeiro profissional |
| recusa o que não é finanças e bloqueia manipulação | não mantém memória entre sessões (o histórico some ao reiniciar) |

Todos os agentes abrem o banco **somente para leitura**, e nenhuma ferramenta MCP escreve dados. A frase "a decisão é sempre dela" está no prompt do Especialista. O guardião impede que números não fundamentados cheguem à pessoa, mas não garante que a consulta interpretou a pergunta como ela quis (veja o caso "quanto eu devo" em `projeto_agentes/README.md`).

## 5. Plano de ação até 11/12

| Ação | Responsável | Esforço |
|---|---|---|
| ~~Escopo `sofrimento` no classificador, com resposta fixa (CVV e SAMU)~~ | feito nesta versão | — |
| Medir o acerto do escopo `sofrimento` com `./prisma.sh orquestrador avaliar` | grupo | 15 min |
| Testes com usuários só com dados fictícios e termo assinado | grupo | já no protocolo |
| Decidir plano pago do Gemini ou só dados fictícios | grupo e mentoria | decisão |
| Teste contrafactual de tom (3 rendas) | grupo | 1 h |
| Rebalancear a base (materiais de orçamento e golpes) | grupo | 1 dia |
| Comando para apagar os dados locais | código | 1 h |
