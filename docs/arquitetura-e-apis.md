# Arquitetura e APIs do Prisma

Entregável das semanas 7 e 8 · versão de 02/12/2026 · branch `development_sprint_02`

## 1. Visão geral

![Arquitetura do Prisma](arquitetura.svg)

O Prisma tem três partes no mesmo repositório:

| Pasta | O que é | Tecnologia |
|---|---|---|
| `PrismaAPP/` | app Android e o servidor do assistente text-to-SQL do app | Kotlin, Compose, Room · Python, FastAPI |
| `projeto_agentes/agente_sql/` | download dos dados da Pluggy e um agente SQL simples, com métricas e benchmark | Python (biblioteca padrão), MCP |
| `projeto_agentes/` | orquestrador (LangGraph) e os agentes MCP: Especialista, Indicadores e Consultas | Python, MCP, LangGraph, Chroma, Gemini |

### Componentes e responsabilidades

| Componente | Porta | Responsabilidade | Usa IA? |
|---|---|---|---|
| **Orquestrador** | 8008 ou CLI | ponto de entrada: barreira de entrada (sem IA), classifica (escopo e destinos), chama os agentes em paralelo por MCP, guardião (todo R$ e % precisa estar nas evidências), junta as respostas, guarda o histórico | Gemini: classificar e juntar |
| **agente-sql** | stdio | perguntas sobre os dados da pessoa, com SQL; saldo, fatura e limite | Gemini: SQL e redação |
| **Especialista** | 8002 | educação financeira com RAG (37 materiais) e análise de onde economizar | Gemini: redação (opcional) |
| **Indicadores** | 8004 | taxas oficiais do Banco Central e simulação do custo de dívidas | não |
| **Consultas** | 8006 | perguntas sobre gastos com o SQL validado do assistente do app (terminal e VS Code) | Gemini |
| **Assistente do app** | 8010 | atende a aba Assistente do app; o SQL roda no celular | Gemini |

### Decisões técnicas e as evidências

| Decisão | Por quê | Evidência |
|---|---|---|
| Os números vêm do SQL e do Python; a IA só escreve | evita valores inventados | guardião com teste (`tests/test_orquestrador.py`); benchmark do agente-sql 37/44 |
| Orquestrador em LangGraph em vez de CrewAI | estado explícito, chamadas em paralelo (`Send`), histórico (checkpointer) e um guardião determinístico entre as etapas | `orquestrador/grafo.py` |
| Agentes como servidores MCP | cada agente é independente e reaproveitável (terminal, VS Code, orquestrador) | `.vscode/mcp.json` |
| Uma fonte de dados (Pluggy) | o app e os agentes leem a mesma `vw_registers` | `projeto_agentes/agente_sql/gerar_banco.py` |
| Banco somente leitura | nenhum agente pode alterar dados | `mode=ro`, `query_only`, autorizador do SQLite |
| Tudo local | privacidade (veja `docs/etica-lgpd-e-vies.md`) | serviços só em `127.0.0.1`, com token |
| Simplificação na quinzena | Coletor, Armazenamento criptografado, Perfil Financeiro, CrewAI e Langflow saíram: a Pluggy tornou o Coletor desnecessário, e menos peças deixaram o fluxo verificável | histórico do Git |

### Fluxo de uma pergunta

1. **Entrada (sem IA):** limita a 500 caracteres e bloqueia manipulação e SQL embutido.
2. **Classificar (Gemini):** escopo (finanças, conversa, fora do escopo) e destinos (`dados`, `conceitos`, `indicadores`); reescreve a pergunta com o histórico.
3. **Consultar em paralelo:** um `Send` por destino, por MCP.
4. **Sintetizar:** o guardião confere cada resposta; com 2+ agentes, o Gemini junta, e o guardião confere de novo.
5. **Finalizar:** resposta e histórico. A telemetria registra tempos e tokens, sem conteúdo.

## 2. APIs externas

| API | Para quê | Quem chama | Autenticação | Dados enviados | Limites e tempo | Se falhar |
|---|---|---|---|---|---|---|
| **Pluggy** (`api.pluggy.ai`) | contas, cartões, categorias e transações do Open Finance | `projeto_agentes/agente_sql/gerar_banco.py` (`./prisma.sh pluggy`) e o app | Client ID + Client Secret → `apiKey` (`POST /auth`) | credenciais e itemIds | timeout de 60 s; limite mensal de atualizações por CPF | o comando para com mensagem clara; o banco local anterior continua valendo |
| **Banco Central, SGS** (`api.bcb.gov.br`) | Selic, IPCA e juros médios do crédito | `indicadores/bcb.py` | nenhuma (pública) | só o código da série | timeout de 15 s; cache local de 12 h | usa o cache vencido e avisa; sem cache, devolve erro e o Especialista segue com "(indisponíveis)" |
| **Gemini** (Google) | classificar, escrever SQL, redigir respostas e embeddings (modo `gemini`) | orquestrador, agente-sql, Especialista, Consultas, assistente do app | `GOOGLE_API_KEY` | pergunta, histórico curto, trechos da base, análise dos gastos e linhas do SQL (detalhes em `docs/etica-lgpd-e-vies.md`) | `LLM_TIMEOUT_S` = 40 s, 2 novas tentativas no orquestrador; cotas do plano | classificador: "não consegui entender agora"; Especialista: devolve os trechos; síntese: mostra as respostas separadas |

### Séries do Banco Central usadas

| Nome no Prisma | Série SGS | O que é |
|---|---|---|
| `selic` | 432 | Selic meta (% a.a.) |
| `ipca_mes` | 433 | IPCA do mês (%) |
| `ipca_12m` | 13522 | IPCA acumulado em 12 meses (%) |
| `rotativo` / `rotativo_mes` | 22022 / 25477 | juros médios do rotativo do cartão (% a.a. / % a.m.) |
| `cheque_especial` / `cheque_especial_mes` | 20741 / 25463 | juros médios do cheque especial |
| `credito_pessoal` | 20748 | juros médios do crédito pessoal (consignado e não consignado) |
| `credito_pf_total` | 20740 | juros médios do crédito livre para pessoa física |

### APIs internas (entre os agentes)

| Ferramenta MCP | Agente | Usada por |
|---|---|---|
| `conversar` | Orquestrador | cliente MCP (VS Code), servidor HTTP 8008 |
| `consultar_financas` | agente-sql | orquestrador (destino `dados`) |
| `perguntar`, `resumo_do_mes`, `buscar_conhecimento`, `status_base`, `atualizar_base` | Especialista | orquestrador (destino `conceitos`) |
| `juros_do_credito`, `indicador`, `historico`, `simular_custo` | Indicadores | orquestrador (destino `indicadores`) e Especialista |
| `perguntar_ao_app`, `status_app` | Consultas | VS Code e terminal |
| `POST /v1/gerar-sql`, `POST /v1/responder` (REST, Bearer) | assistente do app | app Android |

## 3. Organização modular

```
projeto_agentes/
├── orquestrador/   grafo.py (LangGraph), guardas.py (barreiras e guardião), agentes.py (clientes MCP),
│                   avaliacao.py + casos_roteamento.jsonl (avaliação do roteamento), app.py (MCP)
├── especialista/   rag.py, dados.py, formato.py, agente.py (prompt), avaliacao.py, app.py
├── indicadores/    bcb.py (API e cache), consultas.py (simulações), series.py, app.py
├── consultas/      motor.py (reaproveita PrismaAPP/agent/src), app.py
├── comum/          config.py (.env único), telemetria.py, servidor_http.py, cliente_mcp.py
└── tests/          49 testes, sem internet
```

Cada agente segue o mesmo padrão: um módulo com a lógica (testável sem MCP), um `app.py` com as ferramentas MCP e um `__main__.py` com o terminal (`python -m <agente>`).
