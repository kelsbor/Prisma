# MLOps e AIOps no Prisma

Entregável das semanas 7 e 8 · versão de 02/12/2026 · branch `development_sprint_02`

## 1. Ciclo de vida: software e ML juntos

O Prisma tem duas naturezas, e cada uma pede um cuidado diferente:

| Parte | Natureza | Como erra | Como garantimos qualidade |
|---|---|---|---|
| barreiras, guardião, SQL, cálculos, cache do Banco Central | software determinístico | bug no código | **testes automatizados** (o mesmo resultado sempre) |
| classificador, redação, SQL gerado, busca da RAG | comportamento de modelo (Gemini, embeddings) | resposta plausível e errada; muda quando o modelo ou o prompt muda | **avaliações com casos e gabarito**, rodadas a cada mudança de prompt, modelo ou base |
| latência, tokens e custo | operação | lentidão, cota esgotada, custo crescendo | **telemetria** contínua, sem conteúdo |

## 2. O pipeline

```
mudança no código, prompt, modelo ou base
   │
   ├─ CI (GitHub Actions, a cada push): pyflakes, shellcheck, diagramas em dia, 49 + 22 testes
   │
   ├─ avaliações (antes de aceitar mudanças de prompt, modelo ou base; usam o Gemini):
   │     ./prisma.sh orquestrador avaliar          roteamento: escopo e agentes (24 casos)
   │     ./prisma.sh especialista avaliar          busca da RAG: acerto e MRR (22 perguntas)
   │     cd projeto_agentes/agente_sql && python avaliar.py  SQL: fatos esperados na resposta (44 casos)
   │
   └─ operação (o tempo todo):
         ./prisma.sh orquestrador custos           latência p50/p95 por etapa, tokens, custo, guardião
         ./prisma.sh orquestrador avaliar-ponta-a-ponta  qualidade das respostas com dados fictícios
         ./prisma.sh especialista prompts          o prompt exato enviado ao Gemini (auditoria)
```

## 3. Integração contínua

Arquivo: `.github/workflows/testes.yml`. Roda em todo push e pull request na `development_sprint_02` e no `main`:

1. instala as dependências com Python 3.12;
2. `pyflakes` em todos os módulos e no agente-sql;
3. `shellcheck` no `prisma.sh`;
4. confere que os diagramas (`docs/*.svg`) estão iguais aos gerados pelo código;
5. 49 testes de `projeto_agentes` e 22 do `agente-sql`.

O CI não usa segredos nem internet além do `pip`: bancos descartáveis, embeddings falsos e Gemini falso. O resultado aparece na aba **Actions** do GitHub e no pull request.

## 4. Avaliações (validar o que a IA gera)

| Avaliação | O que mede | Casos | Último resultado | Comando |
|---|---|---|---|---|
| Roteamento do orquestrador | escopo, destinos e uso dos dados da pessoa | 24 (`orquestrador/casos_roteamento.jsonl`) | a medir com a chave do Gemini | `./prisma.sh orquestrador avaliar` |
| Busca do Especialista | material certo no 1º trecho e entre os 4; MRR; nota mínima sugerida | 22 (`especialista/perguntas_teste.jsonl`) | modo `lexico`: 67% / 83%, MRR 0,74 | `./prisma.sh especialista avaliar` |
| SQL do agente-sql | todos os fatos esperados na resposta, com gabarito gerado por SQL | 44 (`projeto_agentes/agente_sql/benchmark/casos.jsonl`) | 37/44 (84%) | `python avaliar.py --hoje 2026-11-25` |
| Guardião (em produção) | respostas com número não fundamentado, descartadas | toda pergunta | em `orquestrador custos` | automático |
| Orquestrador ponta a ponta | rota/destinos, agentes, fatos, fontes e juiz de relevância/utilidade | 9 casos de demo; opcionalmente 25 com o banco mock local | a medir em cada execução | `./prisma.sh orquestrador avaliar-ponta-a-ponta` |

**Regra do grupo:** mudança de prompt, de modelo (`GEMINI_MODEL`) ou da base de conhecimento só entra se a avaliação correspondente não piorar. Anote o resultado no pull request.

Por padrão, o benchmark ponta a ponta usa o cenário sintético da Ana em um banco temporário. Para ampliar o conjunto a 25 casos com os dados do mock local, use `--banco-mock`:

```bash
./prisma.sh orquestrador avaliar-ponta-a-ponta --banco-mock
```

Esse modo cria um snapshot temporário de `projeto_agentes/agente_sql/prisma.db`, calcula as referências dos 9 casos originais e acrescenta 16 perguntas do `projeto_agentes/agente_sql/benchmark/casos.jsonl`, executando novamente seus SQLs de referência sobre o snapshot. O CSV legado não é usado. O banco original não é alterado; o snapshot e o cache do Banco Central são apagados ao fim. Use `--banco-mock` somente se esse arquivo contiver dados inteiramente sintéticos: com Arize AX habilitado, inputs, outputs e referências são enviados ao Dataset/Experiment, e as perguntas/respostas também são enviadas ao Gemini para avaliação. `--sem-juiz` desativa as chamadas do juiz sem desativar as chamadas do agente ao Gemini.

O benchmark mede acurácia de rota/destinos, sucesso e latência por agente, cobertura de fatos/fontes, formato de citações, guardrail numérico e latência total. Com o juiz Gemini, também registra notas de 1 a 5 para relevância, completude, fundamentação, especificidade, clareza e segurança; são diagnósticas, não um gabarito determinístico nem critério isolado de aprovação.

## 5. Monitoramento de latência e custo

Arquivo: `comum/telemetria.py`. Cada pergunta ao orquestrador e cada chamada ao Gemini gravam uma linha em `~/.prisma/logs/telemetria.jsonl`:

| Evento | Campos |
|---|---|
| `pergunta` | tempo total, tempo de cada etapa (`classificar`, `agente_dados`, `agente_conceitos`, `agente_indicadores`, `sintetizar`), rota, destinos, resultado do guardião, modelo, versão do prompt |
| `llm` | componente e etapa, modelo, versão do prompt, tempo, tokens de entrada e saída, sucesso ou falha |

**Privacidade:** nunca entram a pergunta, a resposta ou dados financeiros, só tempos, contagens e o tamanho da pergunta. A conversa é identificada por um hash. Desligue com `PRISMA_TELEMETRIA=0`.

O resumo junta essa telemetria com as métricas que o agente-sql já grava em `projeto_agentes/agente_sql/metricas.db`:

```bash
./prisma.sh orquestrador custos            # Windows: .\prisma.ps1 orquestrador custos
./prisma.sh orquestrador custos --dias 7 --json
```

Ele mostra: perguntas, tempo total p50 e p95, tempo de cada etapa, rotas, quantas respostas o guardião descartou, chamadas ao Gemini por componente (com falhas, latência, tokens e versões do prompt) e o total de tokens. O **custo** aparece quando os preços do modelo estão no `.env` (`PRISMA_PRECO_ENTRADA_1M` e `PRISMA_PRECO_SAIDA_1M`, em US$ por 1 milhão de tokens, conforme a tabela de preços do Gemini). O Prisma não traz preços embutidos, para não mostrar um custo desatualizado.

### Arize AX: traces, datasets e experiments

Configure `ARIZE_API_KEY` e `ARIZE_SPACE_ID` no `.env` a partir da configuração do seu Space em [app.arize.com](https://app.arize.com), e habilite a integração:

```bash
# no .env: PRISMA_ARIZE=1
./prisma.sh orquestrador avaliar-ponta-a-ponta
# alternativa mais barata, sem LLM-as-judge:
./prisma.sh orquestrador avaliar-ponta-a-ponta --sem-juiz
```

O SDK `arize[otel]` usa o coletor OTLP oficial do AX; `app.arize.com` é a interface e não deve ser configurada como endpoint OTLP. `ARIZE_PROJECT_NAME` (padrão `prisma`) define o projeto dos traces. O benchmark cria Dataset e Experiment no Space configurado, separadamente do projeto de tracing normal. A instrumentação MCP automática permanece desativada por causa do erro de contexto assíncrono; os processos Python exportam spans próprios. Falha na exportação não deve impedir a resposta.

**Privacidade:** conversas comuns registram apenas spans e atributos operacionais, sem pergunta, resposta, prompts ou evidências. Somente `avaliar-ponta-a-ponta` liga a captura de conteúdo, restrita aos casos e ao banco sintéticos (temporários, inclusive no modo `--banco-mock`); o comando também registra inputs/outputs das chamadas ao Gemini. Não defina `PRISMA_ARIZE_CONTEUDO=1` para conversas com dados reais. O benchmark usa um snapshot público do BCB, congelado em cache temporário. `PRISMA_TELEMETRIA=0` controla separadamente os arquivos locais sem conteúdo.

O benchmark cria/reutiliza um Dataset com os exemplos, perguntas, referências esperadas e metadata. O nome inclui data e fingerprint dos casos/gabaritos; mudanças no conjunto criam outro Dataset. Cada execução cria um Experiment nomeado com a versão curta dos prompts, modelo e metadados. O CLI continua mostrando o relatório local e o identificador do Dataset/Experiment; `--json` permite guardar o resultado em JSON.

Na UI do AX, abra **Datasets & Experiments**, selecione `prisma-orquestrador-e2e-*` e consulte os Experiments associados. Compare execuções e versões de prompt pelos scores agregados; abra um exemplo para ver input, referência, output, avaliações e o trace da tarefa, incluindo spans de orquestração, chamadas dos agentes, LLM, guardrails e latência. Os avaliadores por exemplo incluem rota, destinos, sucesso/latência de cada agente, fatos, termos/fontes, citações e guardrail; com juiz ativado, há seis dimensões semânticas com justificativa. O comando separado `especialista avaliar` continua registrando hit@k/MRR agregados, não um Experiment por pergunta. As chamadas internas dos agentes MCP rodam em processos separados: seus traces vão para o mesmo projeto, mas não são automaticamente vinculados ao trace do Experiment. A UI cobre comparação e drill-down; para gráficos customizados não presentes na UI, use o JSON do CLI ou exporte os resultados para uma ferramenta local.

Esses scores não provam, sozinhos, correção financeira ou qualidade das fontes. `numeric_grounding_rate` mede somente se os números avaliados passaram pelo guardião, o check de citação mede formato, e o juiz é variável. Revise falhas e referências por exemplo e complemente com validação humana.

Para contexto do fluxo, guardrails e métricas candidatas por agente, consulte [`docs/context.md`](context.md).

### Como ler

- **Etapa mais lenta:** normalmente o Especialista (busca e redação) ou o agente-sql (duas chamadas ao Gemini). É onde vale otimizar.
- **Falhas do Gemini:** subindo, indicam cota esgotada ou instabilidade; o orquestrador já tenta 2 vezes e tem respostas de reserva.
- **Guardião descartando muito:** o prompt de algum agente está deixando o modelo reescrever números (foi assim que encontramos o problema do formato "R$ 2,227.60").
- **Custo por pergunta:** multiplicado pelo número esperado de perguntas por mês, dá o custo de operação (veja a seção 7).
- **Correção financeira:** a proporção de `numeric_grounding_rate` mede números sustentados pelas evidências; use benchmarks e revisão para avaliar intenção, citações e correção semântica.

## 6. Versionamento

| O quê | Como |
|---|---|
| código, prompts, casos de teste, base de conhecimento | Git (branch `development_sprint_02`, pull request para o `main`) |
| versão de cada prompt em uso | hash curto do texto do prompt, gravado em cada evento da telemetria (`prompt_versao`); se dois valores aparecem no resumo, o prompt mudou no período |
| modelo do Gemini | `GEMINI_MODEL` no `.env`, gravado em cada evento |
| índice da RAG | um índice por modo de embeddings (`~/.prisma/rag/<modo>`), com manifesto por arquivo (hash); `especialista status` |
| dependências | `requirements.txt` com versões mínimas (o `mcp` fixado) |
| redes neurais (experimento) | MLflow na branch `rede-neural` |

## 7. Custo e benefício

| Item | Custo | Observação |
|---|---|---|
| Pluggy | plano da Pluggy | uso pessoal pelo Meu Pluggy |
| Banco Central | gratuito | API pública, com cache de 12 h |
| Gemini | tokens por pergunta (veja `orquestrador custos`) | uma pergunta usa de 1 a 4 chamadas: classificar, o agente (1 ou 2) e, com 2+ agentes, juntar |
| Infraestrutura | nenhuma | tudo roda no computador da pessoa |

Benefício esperado: a pessoa entende para onde vai o dinheiro e quanto uma dívida custa, com números conferidos e fontes, sem montar planilhas. Os testes com usuários (`docs/testes-com-usuarios.md`) medem esse benefício: tempo para concluir as tarefas, acerto e a nota de usabilidade (SUS).

## 8. O que ainda falta

- Rodar `orquestrador avaliar` com a chave e registrar o resultado aqui.
- Avaliação de ponta a ponta do orquestrador com respostas (não só o roteamento).
- Alerta automático quando a latência p95 ou as falhas passarem de um limite.
- Medir a busca do Especialista nos modos `local` e `gemini`.
- Definir se a UI do Arize AX atende aos limites operacionais desejados ou se é necessário um mecanismo de alerta separado.
