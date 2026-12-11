# Prisma

[![testes](https://github.com/kelsbor/Prisma/actions/workflows/testes.yml/badge.svg?branch=development_sprint_02)](https://github.com/kelsbor/Prisma/actions/workflows/testes.yml)

**Organização financeira com agentes de IA, a partir dos seus dados do Open Finance.**

O Prisma reúne as contas e os cartões da pessoa pela **Pluggy** (Open Finance) e oferece um **orquestrador** que conversa com a pessoa e coordena agentes que respondem perguntas sobre os gastos, explicam conceitos de educação financeira com fontes e trazem as taxas oficiais do Banco Central. Os números vêm sempre de SQL e de Python; a IA só escreve o texto. As decisões continuam com a pessoa.

> Projeto do **Challenge 2: Bem-estar**. Pergunta norteadora: *a IA vai substituir o humano ou ampliar o seu potencial?* O Prisma aposta na segunda opção: os agentes cuidam da parte mecânica, e a pessoa decide.

| | |
|---|---|
| **Grupo** | Prisma |
| **Integrantes** | Alvaro, Carlos, Kelvin, Mariana, Prisciele, William |
| **Big Idea** | Bem-estar |
| **Status** | MVP em desenvolvimento (branch `development_sprint_02`) |

## Entregável das semanas 7 e 8 (11/12)

| Item | Onde está |
|---|---|
| **Arquitetura** | [`docs/arquitetura-e-apis.md`](docs/arquitetura-e-apis.md): componentes, decisões técnicas com evidências, fluxo de uma pergunta e organização modular; diagramas em `docs/` |
| **APIs** | [`docs/arquitetura-e-apis.md`](docs/arquitetura-e-apis.md#2-apis-externas): Pluggy, Banco Central e Gemini (o que recebem, limites e o que acontece quando falham) e as ferramentas MCP entre os agentes |
| **MLOps** | [`docs/mlops.md`](docs/mlops.md): CI no GitHub Actions, avaliações (roteamento, RAG, SQL), telemetria de latência, tokens e custo, versionamento e custo × benefício |
| **Avaliação ética (LGPD e viés)** | [`docs/etica-lgpd-e-vies.md`](docs/etica-lgpd-e-vies.md): dados tratados, princípios da LGPD no código, o que vai ao Gemini, viés medido da base de conhecimento, bem-estar e limites de autonomia |
| **Testes com usuários** | [`docs/testes-com-usuarios.md`](docs/testes-com-usuarios.md): protocolo com 7 tarefas, termo de consentimento, SUS e teste de viés; dados fictícios com `./prisma.sh demo`; planilhas em `docs/testes-com-usuarios-*.csv` |

## Organização do repositório

| Pasta | O que é | Tecnologia | Documentação |
|---|---|---|---|
| [`mobile-app/`](mobile-app) | **App Android** de finanças pessoais (Início, Transações, Resumos, Assistente e Ajustes) e o **servidor do assistente** text-to-SQL do app | Kotlin, Jetpack Compose, Room, Hilt · Python, FastAPI, Gemini | [README do app](mobile-app/README.md) |
| [`agents/agente_sql/`](agents/agente_sql) | **Download dos dados da Pluggy** para um banco local e um **agente SQL simples**, com métricas e benchmark | Python (biblioteca padrão), MCP | [README do agente-sql](agents/agente_sql/README.md) |
| [`agents/`](agents) | **Orquestrador** (LangGraph) e **agentes MCP locais**: Especialista (RAG com 37 materiais de educação financeira), Indicadores (Banco Central) e Consultas (SQL validado), com o `prisma.sh`/`prisma.ps1` que sobe tudo | Python, MCP, Chroma, Gemini | [README dos agentes](agents/README.md) |
| [`web-app/`](web-app) | **Interface Web local** para consultar e explorar as finanças; os testes da interface ficam junto do app | React, TypeScript, Vite | [README Web](web-app/README.md) |

## Arquitetura

![Arquitetura do Prisma](docs/arquitetura.svg)

**Como as partes se conectam:**

- **Um orquestrador na frente.** A pessoa conversa com o orquestrador (LangGraph). Ele bloqueia manipulação e o que não for finanças, escolhe os agentes (dados → agente-sql, conceitos → Especialista, indicadores → Banco Central), chama-os em paralelo por MCP e só responde depois que o **guardião** confere todo R$ e % nas evidências de cada agente. Guarda o histórico da conversa ("e no mês anterior?").
- **Uma fonte de dados: a Pluggy.** No celular, o app sincroniza contas e transações para o banco do aparelho (Room). No computador, o `agente-sql` baixa os mesmos dados para `~/.prisma/app/prisma.db`. Os dois bancos têm as mesmas tabelas e a mesma view **`vw_registers`**, uma linha por transação, com categoria em português e os campos prontos `valor_gasto` e `valor_entrada`. Pagamento de fatura e transferências entre contas próprias não contam como gasto.
- **Os agentes leem, nunca gravam.** O banco é aberto somente para leitura por todos os agentes.
- **Os agentes conversam por MCP.** O Especialista pede as taxas do Banco Central ao Agente de Indicadores a cada pergunta. Os agentes também podem ser usados como ferramentas no chat do VS Code em modo agente.
- **O app conversa com o seu assistente.** O app manda a pergunta ao servidor do assistente, recebe o SQL, executa no próprio celular e manda só o resultado para o servidor redigir a resposta. Os dados financeiros ficam no aparelho.
- **Um `.env` único** em `agents/` guarda as credenciais da Pluggy, a chave do Gemini e o token do app, e serve aos agentes, ao `agente-sql` e ao servidor do assistente (quando sobe pelo `prisma.sh`).

![Dados da Pluggy](docs/dados-pluggy.svg)

### Os agentes

| Agente | Onde | Porta | O que responde |
|---|---|---|---|
| **Orquestrador** | `agents/orquestrador` | 8008 ou CLI | qualquer pergunta de finanças: decide os agentes, junta as respostas e confere os números |
| **Especialista** | `agents/especialista` | 8002 | dúvidas de educação financeira, com fonte e página; com os dados da pessoa (`--com-dados`), aponta onde ela pode economizar (maiores gastos dos últimos 90 dias, gastos recorrentes, uso do limite do cartão, parcelas futuras) |
| **Indicadores** | `agents/indicadores` | 8004 | juros médios do rotativo, do cheque especial e do crédito pessoal, Selic e inflação, direto da API do Banco Central; simula quanto uma dívida cresce |
| **Consultas** | `agents/consultas` | 8006 | totais e listas exatas sobre os gastos, com o SQL validado e o guardião que confere todo valor em R$ |
| **agente-sql** | `agents/agente_sql` | stdio | perguntas com SQL simples, incluindo saldo, fatura e limite dos cartões |
| **Assistente do app** | `mobile-app/agent` | 8000 ou 8010 | as perguntas feitas na aba Assistente do app |

## Como rodar

### Computador: agentes e dados (Linux, WSL ou Windows)

```bash
./prisma.sh iniciar          # cria o .venv, instala, cria o .env e sobe os 3 agentes
nano agents/.env                # PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET, PLUGGY_ITEM_IDS e GOOGLE_API_KEY
./prisma.sh pluggy           # baixa contas e transações da Pluggy
./prisma.sh indexar          # monta o índice da base de conhecimento
./prisma.sh reiniciar

./prisma.sh orquestrador chat     # conversa com todos os agentes (ex.: "onde posso economizar?")
./prisma.sh especialista perguntar "Como saio do rotativo?" --com-dados
./prisma.sh consultas perguntar "Quanto gastei com mercado em outubro?"
./prisma.sh sql "Qual meu saldo e quanto tenho de limite?"
./prisma.sh indicadores juros
```

No **Windows**, use o `prisma.ps1` com os mesmos comandos (`.\prisma.ps1 iniciar`, `.\prisma.ps1 pluggy`...), ou no **VS Code** rode tudo por **Ctrl+Shift+P → Tasks: Run Task**, sem digitar comandos.

Passo a passo completo, comandos e problemas comuns: [README dos agentes](agents/README.md).

### Celular: app Android

1. Suba o servidor do assistente: `./prisma.sh app` (porta 8010, usa o mesmo `.env`) ou pelo [README do app](mobile-app/README.md) (porta 8000, com `uv`).
2. Em `mobile-app/local.properties`, aponte `assistant.url` para a porta usada (`http\://127.0.0.1\:8010/` ou `\:8000/`) e copie o token para `assistant.token`.
3. Conecte o celular (ou abra o emulador) e rode `adb reverse tcp:<porta> tcp:<porta>`.
4. No Android Studio (Rabbit 2 ou mais novo), clique em **Run 'app'** e informe as credenciais da Pluggy no passo a passo do app.

O app funciona sem o servidor; só a aba **Assistente** depende dele.

### Interface Web

```bash
npm --prefix web-app ci
./prisma.sh web
```

O comando compila a interface e inicia a API local na porta 8011.

### Testes

```bash
./prisma.sh testes                                # testes dos agentes, API Web e agente-sql
cd mobile-app && ./gradlew test                   # app (testes unitários)
cd mobile-app/agent && uv run pytest               # servidor do assistente
npm --prefix web-app run lint                     # interface Web
npm --prefix web-app run build
```

## Segurança e privacidade

- **Dados reais ficam na máquina ou no celular.** O banco local da Pluggy não vai para o Git (o `.gitignore` da raiz bloqueia `*.db`, `.env` e `config.json`) e é aberto somente para leitura.
- **Segredos só no `.env`** (e no `local.properties` do app). Nunca os cole em chats, issues ou commits.
- **O que sai da máquina:** a Pluggy recebe as credenciais e devolve os dados; o Gemini recebe a pergunta e, para redigir, a análise dos gastos ou o resultado do SQL; o Banco Central recebe só códigos de séries. Com dados reais, use uma chave do **plano pago** do Gemini: na camada gratuita, o Google pode usar o conteúdo para melhorar os produtos ([avaliação de LGPD](docs/etica-lgpd-e-vies.md)).
- **Telemetria sem conteúdo:** latência, tokens e custo são registrados sem a pergunta, a resposta ou dados financeiros.
- **No app**, as credenciais da Pluggy ficam cifradas no Android Keystore, e o servidor do assistente nunca acessa o banco do celular.
- **Guardrails:** SQL validado (um `SELECT`, só na `vw_registers`), filtro de manipulação, execução somente leitura com limite de linhas e tempo, e conferência de todo valor em R$ citado na resposta. Detalhes no README de cada parte.

## Estrutura

```
Prisma/
├── .gitignore            # bloqueia .env, bancos *.db e config.json em todo o repositório
├── .github/workflows/    # CI: verificações e testes a cada push
├── docs/                 # entregável: arquitetura e APIs, MLOps, ética (LGPD e viés), testes com usuários;
│                         # diagramas (python docs/gerar_diagramas.py) e contexto técnico
├── prisma.sh             # sobe e controla os agentes; pluggy, app, sql (Linux/WSL); entra em agents/
├── prisma.ps1            # o mesmo, para Windows
├── .vscode/              # tarefas, depuração e MCP no VS Code
├── mobile-app/
│   ├── app/              # app Android (Kotlin, Compose, Room)
│   └── agent/            # servidor do assistente text-to-SQL (FastAPI)
├── web-app/              # interface React e testes da API Web
└── agents/
    ├── orquestrador/     # LangGraph: barreiras, roteamento, guardião, histórico e avaliação do roteamento
    ├── especialista/     # RAG, resumo do mês, avaliação da busca
    ├── indicadores/      # API do Banco Central
    ├── consultas/        # SQL validado com o código do assistente do app
    ├── agente_sql/       # gerar_banco.py (Pluggy), agente SQL, servidor MCP, métricas e benchmark
    ├── web/              # API Python que serve a interface Web
    ├── comum/            # .env único, telemetria, servidor HTTP com token
    ├── demo/             # dados fictícios da "Ana" para demonstração e testes com usuários
    ├── base_conhecimento/
    ├── tests/            # testes dos agentes; tests/agente_sql/ para o agente-sql
    └── .env.example      # modelo do .env único
```

## Próximos passos

- Rodar os testes com usuários e registrar os resultados em `docs/testes-com-usuarios.md`.
- Rebalancear a base de conhecimento (hoje 47,8% sobre investimentos; pouco sobre orçamento e golpes).
- Notificações dos agentes para o app (mudanças de gasto, variação dos juros).
- Persistir o histórico do orquestrador (hoje fica na memória do processo).
- Medir a busca do Especialista com os modos `local` e `gemini` e limpar a base de conhecimento (páginas com ruído de OCR).

## Branches

| Branch | Conteúdo |
|---|---|
| `development_sprint_02` | versão atual do projeto |
| `main` | será atualizada a partir de `development_sprint_02` por pull request |
| `rede-neural` | experimentos de redes neurais (autoencoder e MLP) da sprint anterior |
