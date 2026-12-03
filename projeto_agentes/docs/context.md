# Contexto do projeto Prisma: agentes, guardrails e métricas

Este documento é um ponto de partida para futuras implementações e deve ser atualizado quando a arquitetura, os agentes ou as políticas de privacidade mudarem.

## Objetivo e estado

O Prisma é um MVP de organização financeira doméstica. Os serviços Python rodam localmente; os dados financeiros vêm do Open Finance/Pluggy e ficam em SQLite. Um orquestrador LangGraph recebe perguntas e coordena agentes MCP. O código do projeto está em `projeto_agentes/`; o agente-sql e o PrismaAPP são componentes irmãos do repositório, integrados por configuração compartilhada.

Os princípios do projeto são: cálculos e números vêm de código, SQL ou fontes oficiais; o LLM classifica/explica, sem inventar valores; cada resposta financeira deve ser rastreável a evidências; dados e credenciais devem permanecer locais sempre que possível.

## Arquitetura e fluxo de uma pergunta

1. A entrada é normalizada e guardrails determinísticos bloqueiam mensagens vazias, longas ou tentativas óbvias de manipulação.
2. O classificador Gemini decide se a mensagem é conversa, fora do escopo ou finanças; para finanças, escolhe um ou mais destinos e expande referências ao histórico.
3. O grafo chama em paralelo os agentes necessários por MCP:
   - **dados**: agente-sql (`../agente-sql`), para transações, saldo, fatura e limites;
   - **conceitos**: Especialista, para educação financeira baseada em RAG e, quando solicitado, no resumo financeiro calculado localmente;
   - **indicadores**: Agente de Indicadores, para taxas/séries do Banco Central e simulações determinísticas.
4. O guardião do orquestrador compara os valores em reais e percentuais de cada resposta com as evidências devolvidas pelo agente. Valores sem suporte são descartados em favor dos dados/evidências.
5. Se há mais de um agente, o Gemini sintetiza as respostas e o guardião confere novamente; caso contrário, usa-se diretamente a resposta do agente. Agentes indisponíveis e respostas de reserva não devem impedir que uma parte válida seja respondida.

O Agente de Consultas é outro serviço MCP, com geração e validação SQL somente leitura sobre `vw_registers`; o orquestrador usa o agente-sql para os dados pessoais por também cobrir contas e cartões.

## Guardrails e limites atuais

- **Entrada/orquestrador:** normalização, limite de caracteres, filtro heurístico de padrões de prompt injection/SQL e classificação de escopo pelo LLM. O filtro lexical é incompleto; a avaliação de roteamento usa casos com gabarito.
- **SQL:** consultas somente leitura, validação de tabelas/operadores, limites de linhas/tempo e uma correção controlada; nenhuma query é considerada correta apenas por ter sido aceita.
- **RAG/Especialista:** recuperação Chroma com nota mínima, resposta baseada em fontes e números explicitamente fornecidos. A avaliação atual mede recuperação (acerto@k/MRR), não toda a correção semântica da redação.
- **Indicadores:** dados oficiais do SGS/BCB, cache de 12 horas com indicação de cache antigo; simulações calculadas em Python e teto legal do rotativo.
- **Guardião numérico:** prova suporte para R$ e %, mas não prova sozinho que todo o texto está semanticamente correto, que a classificação foi certa ou que uma fonte é atual.
- **Privacidade:** `comum/telemetria.py` grava eventos locais sem pergunta/resposta/dados financeiros. Em contraste, `especialista/log_prompts.py` registra prompts e respostas (podem conter dados financeiros) quando habilitado; requer tratamento separado e aviso claro. O Gemini já pode receber informações financeiras em alguns fluxos, conforme README e consentimento/configuração do usuário.

## Telemetria e avaliações existentes

- `~/.prisma/logs/telemetria.jsonl`: tempos por etapa, tokens, custo estimado, modelo/hash do prompt, rota/destinos e estado do guardião; desligável com `PRISMA_TELEMETRIA=0`.
- `./prisma.sh orquestrador custos`: resumo CLI de volume, p50/p95, rotas, falhas, tokens/custos e guardião.
- `orquestrador/avaliacao.py`: acurácia de escopo/destinos e `usar_meus_dados` em casos etiquetados.
- `especialista/avaliacao.py`: recuperação RAG, acerto@1/@k, MRR e notas de relevância.
- `../agente-sql`: benchmark SQL independente e banco de métricas; parte das métricas é incorporada ao resumo CLI local. O CSV legado `perguntas_respostas_prisma(in).csv` cobre respostas do SQL por inclusão de fatos, mas não testa o orquestrador nem mede utilidade.
- `orquestrador/avaliacao_ponta_a_ponta.py`: benchmark ponta a ponta com as tarefas do protocolo de testes com usuários e banco sintético temporário. Mede rota, destinos, disponibilidade, cobertura de fatos/fontes e latência; juiz LLM complementar avalia relevância, completude, fundamentação, especificidade, clareza e segurança.
- Testes locais cobrem roteamento, guardrails, síntese, telemetria, RAG, SQL e cálculo do BCB. O benchmark ponta a ponta não substitui testes com usuários: o juiz LLM é variável e as notas devem ser interpretadas junto às falhas objetivas e à revisão humana.

## Métricas a priorizar por componente

| Componente | Qualidade/correção | Segurança/confiabilidade | Operação |
|---|---|---|---|
| Orquestrador | acerto de escopo/destino e conclusão do fluxo em benchmark etiquetado | taxa de fallback, falha de síntese, agente indisponível | volume, latência total/por etapa, erros/timeouts |
| Dados / SQL | valores da resposta suportados pelas linhas SQL; resultados do benchmark | SQL rejeitado, tentativas de correção, resultados vazios | latência, tokens e falhas |
| Especialista | acerto@k/MRR; suporte das alegações e números; cobertura/correção das citações | fallback sem LLM e fonte insuficiente | latência de retrieval/geração, tokens/custo |
| Indicadores | valores/referências e simulações comparados a dados/fórmulas determinísticas | API indisponível, cache antigo e erros de entrada | latência, taxa de cache, falhas |
| Guardrails | taxa de valores fundamentados; benchmark de falsos bloqueios | volume de entradas bloqueadas e de respostas numéricas descartadas | taxa de fallback após descarte |
| Ponta a ponta | respostas verificadas por gabarito/dados sintéticos e feedback humano categórico | fidelidade às evidências, recusa correta e ausência de vazamento | sucesso, latência, tokens/custo por solicitação |

Não confundir taxa de resposta com precisão. O guardião atual sustenta somente os números que analisa; benchmarks com gabarito e revisão humana continuam necessários para intenção, semântica, fontes e utilidade.

## Observabilidade escolhida: Arize Phoenix local

Phoenix é opt-in e self-hosted: `uvx arize-phoenix serve` inicia a UI em `http://localhost:6006`; `PRISMA_PHOENIX=1` habilita tracing. O exporter envia OTLP/HTTP para `http://127.0.0.1:6006/v1/traces` e aceita somente loopback. Conversas comuns exportam spans e atributos operacionais, sem texto. O comando `orquestrador avaliar-ponta-a-ponta` habilita OpenInference de LangChain e input/output nos spans, usando apenas casos e banco sintéticos; por padrão cria dados no projeto `prisma-avaliacao`. A instrumentação MCP automática foi desabilitada para evitar erros de contexto assíncrono. O benchmark é Dataset/Experiment com scores por exemplo; a avaliação de retrieval `especialista avaliar` ainda registra hit@k/MRR apenas como scores agregados.

### Métricas prioritárias

- **Orquestrador:** acerto de escopo/destino nos casos etiquetados, agentes acionados, latência por etapa, fallback e resultado final.
- **Dados/SQL:** status, linhas retornadas/truncadas, latência, correções/erros e benchmark de resposta contra linhas SQL. A telemetria detalhada do agente-sql continua no banco local `metricas.db`.
- **Especialista:** retrieval hit@k/MRR em avaliações, quantidade/nota dos trechos recuperados, geração/fallback, fontes, latência, citações e suporte das afirmações.
- **Indicadores:** origem API/cache, cache antigo, disponibilidade, referência e latência; comparar simulações com as fórmulas e benchmarks.
- **Guardrails:** valores em R$/% aceitos ou descartados, taxa de fundamentação numérica e falsos positivos medidos com casos etiquetados.
- **Operação:** volume, p50/p95, tokens/custo estimado e taxa de falha.

`numeric_grounding_rate` mede somente se os números analisados pelo guardião aparecem nas evidências; não prova correção semântica, intenção certa ou atualidade da fonte. Avaliações com gabarito e revisão humana seguem necessárias. Scores do comando de avaliação não incluem perguntas, respostas ou linhas individuais.

### Privacidade e operação

Somente a execução do benchmark ponta a ponta captura inputs/outputs; ela usa uma base sintética temporária e um snapshot público do BCB. Conversas normais não exportam conteúdo. Não habilite `PRISMA_PHOENIX_CONTEUDO=1` em interações com dados reais. Mantenha Phoenix local, defina retenção e limpe traces/datasets quando apropriado. A telemetria JSONL local continua sem conteúdo e pode ser desligada separadamente com `PRISMA_TELEMETRIA=0`. Falhas de inicialização ou criação de spans devem ser fail-open: nunca impedir uma resposta.

Pontos de entrada instrumentados: `orquestrador`, `especialista`, `indicadores` e `consultas`. O agente-sql é um processo irmão; sua instrumentação de servidor pode ser habilitada separadamente se for necessário correlacionar os spans internos, enquanto o cliente MCP do orquestrador mede a chamada.

## Referências

- [README do projeto](../README.md): arquitetura, ferramentas, guardrails, privacidade e comandos.
- [MLOps atual](../../docs/mlops.md): avaliações, CI e telemetria local.
- [Phoenix self-hosting](https://arize.com/docs/phoenix/self-hosting), [início local](https://arize.com/docs/phoenix/get-started), [visão geral](https://arize.com/docs/phoenix).
- [Langfuse self-hosting](https://langfuse.com/self-hosting) e [Opik self-host](https://www.comet.com/docs/opik/self-host/overview): alternativas avaliadas.
