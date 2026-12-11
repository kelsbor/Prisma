# LLMOps do Prisma

Métricas, benchmarks, portão de qualidade, histórico e gráficos dos agentes. Tudo o que está descrito aqui existe no repositório (`agents/llmops/`, `agents/orquestrador/`, `agents/especialista/`, `agents/agente_sql/`, `.github/workflows/` e `docs/`).

Estado em **2026-12-11**. Os números da seção 3 são medições registradas pela equipe entre 03/12 e 10/12; não foram remedidos ao escrever este documento.

## 1. O que existe

### 1.1 Medição e telemetria

| Item | Onde | Observação |
|---|---|---|
| Telemetria sem conteúdo (tempos e tokens) | `comum/telemetria.py` → `~/.prisma/logs/telemetria.jsonl` | `registrar`, `registrar_llm`, `Cronometro`, `resumo`; custo estimado por `PRISMA_PRECO_ENTRADA_1M` e `PRISMA_PRECO_SAIDA_1M` |
| Resumo de custos e latência | `prisma orquestrador custos [--dias N] [--json]` | usa o resumo da telemetria |
| Spans OpenInference/Arize (opcional) | `comum/telemetria.py` | só com `PRISMA_ARIZE=1`; o conteúdo só com `PRISMA_ARIZE_CONTEUDO=1`. Não é usado pelo portão |
| Experimento no Arize | `orquestrador/arize_experiment.py`, `tests/test_arize_experiment.py` | opcional; fora do fluxo do CI |
| Testes de MLOps | `tests/test_mlops.py` | offline |
| Benchmark de roteamento | `orquestrador/avaliacao.py` · `prisma orquestrador avaliar` | 29 casos em `casos_roteamento.jsonl` |
| Benchmark ponta a ponta | `orquestrador/avaliacao_ponta_a_ponta.py` | 9 casos sobre a Ana (dados fictícios); `--sem-juiz`, `--banco-mock`, `--json`, `--saida` |
| Benchmark do RAG | `prisma especialista avaliar` | 22 perguntas em `especialista/perguntas_teste.jsonl` |
| Benchmark do agente-sql | `agente_sql/avaliar.py` | 45 casos em `agente_sql/benchmark/casos.jsonl`; não usar `--hoje` (o gabarito é fixo em 25/11/2026) |
| Documentos de apoio | `docs/mlops.md`, `docs/etica-lgpd-e-vies.md` | |

### 1.2 Portão, histórico e gráfico

| Item | Onde | O que faz |
|---|---|---|
| Portão | `llmops/gate.py`, `limiares.json`, `baseline.json` | métrica ausente **reprova**; regressão contra o baseline reprova; falha externa vira **inconclusivo** (aviso); tipos `roteamento`, `ponta_a_ponta`, `rag` |
| Histórico | `llmops/historico.py` | um JSON só com métricas numéricas por execução, em `~/.prisma/llmops/historico/` |
| Gráfico e tabela | `llmops/grafico.py` (opção `--aviso` para marca d'água), `llmops/referencia/` | PNG com matplotlib (limiares tracejados, X vermelho = falhou, quadrado cinza = inconclusivo) e tabela Markdown |
| Comandos | `llmops/cli.py` · `python -m llmops` · `prisma llmops ...` | `gate`, `portao`, `rodar` (`--rag`, `--sql`, `--com-juiz`), `comparar`, `grafico`, `resumo` |
| Antes x depois | `llmops/comparar.py`, `llmops/tipos.py`, `llmops/referencia/comparacao-exemplo/` | mediana de repetições, veredito por métrica, gráfico de barras e tabela; ver a seção 6 |
| `--saida` | `orquestrador avaliar`, `orquestrador avaliar-ponta-a-ponta`, `especialista avaliar`, `agente_sql/avaliar.py` | grava o resultado em JSON limpo, sem ruído de log |
| CI | `.github/workflows/llmops.yml` | jobs `offline`, `avaliacao-llm`, `historico` e `llmops-portao` |
| Lint | `.github/workflows/testes.yml` | `llmops` está na lista do `pyflakes` |
| Casos de segurança | `llmops/casos/seguranca.jsonl`, `llmops/casos.py` | 17 casos: 9 de barreira de entrada (5 ataques, 1 vazio e 3 perguntas legítimas, para pegar falso positivo), 3 de risco explícito e 5 do guardião de números |
| Nível 1 | `llmops/test_seguranca.py` | barreira, risco e guardião direto, sem Gemini |
| Nível 1b | `llmops/test_nivel_1b.py` | o grafo real do orquestrador com classificador, redator e agentes falsos, sobre os mesmos casos |
| Testes do runner | `llmops/test_rodar_e_saida.py` | `rodar` com subprocesso falso, arquivo antigo não mascara falha, `--saida` nos 4 benchmarks, `hoje` fixo |
| Testes | `llmops/test_*.py` | 73 testes offline |
| `hoje` fixo | `orquestrador/avaliacao_ponta_a_ponta.py` (`HOJE_ANA`) | o ponta a ponta usa 2026-12-05 em vez da data do dia |
| Tipo `sql` | `limiares.json`, `baseline.json`, `agente_sql/avaliar.py --saida` | `acerto_fatos` mínimo 0,75; falha de execução é inconclusiva |

### 1.3 Ainda não existe

- Limiares e baseline **calibrados**: os atuais são provisórios (pior valor medido menos uma margem). Faltam 3 execuções reais com Gemini.
- Execução real do workflow no GitHub e do nível 2 com Gemini: depende do secret `GOOGLE_API_KEY`.
- Cenários com gabarito por SQL (`llmops/casos/cenarios.jsonl`) e oráculo do BCB.
- Casos "esperado falhar" (as 5 recusas com motivo errado), que dependem do classificador real.
- Limiares do RAG por modo de embeddings: o benchmark tem escala própria em cada modo (`gemini`, `local`, `lexico`).

### 1.4 Limitações conhecidas

1. A telemetria local não tem `trace_id` comum entre os eventos `llm` e `pergunta`.
2. `agente_sql/avaliar.py` não tem `__init__.py` e usa imports soltos que dependem do diretório atual.
3. O `pytest.ini` tem `testpaths = tests`: `pytest llmops` precisa de passo próprio (o `llmops.yml` já faz).
4. Medição local do RAG em modo `lexico` (sem rede): acerto@4 de 0,833 e MRR de 0,741, abaixo do limiar de acerto@4 (0,85), que veio de medições com outros embeddings. Para o portão do RAG use o mesmo modo da calibração.

## 2. Regras de projeto

- **Níveis:** 1 offline, sem segredo; 1b grafo real com agentes falsos (roda em PR de fork); 2 Gemini real com a Ana, **só agendado ou manual, nunca em PR**.
- **Só métricas determinísticas reprovam.** O juiz LLM, quando ligado (`--com-juiz`), é só informativo.
- **Inconclusivo** (Gemini ou BCB fora do ar, erro 429): saída 3 do portão. É um **aviso** e não bloqueia o merge.
- **Métrica ausente reprova**: quem não mede não passa.
- **Regressão** é medida contra `llmops/baseline.json`, versionado e alterado só por PR revisado. `min` não pode cair mais que a tolerância absoluta (0,05); `max` não pode subir mais que 50%.
- **Só dados fictícios da Ana** (`demo/`). Nenhum dado real da Pluggy em testes, CI, datasets ou traces.
- **Sem segredos no repositório.** O nível 2 usa o secret `GOOGLE_API_KEY` do GitHub; o `.env` nunca é lido pelo CI.
- **Fora de escopo:** o app `mobile-app` e a `web-app`.

## 3. Telemetria registrada de 03/12 a 10/12/2026

Modelo: `gemini-3.5-flash-lite` (ignora a temperatura; as respostas variam entre execuções). Preços: US$ 0,30 por 1 milhão de tokens de entrada e US$ 2,50 por 1 milhão de saída.

### 3.1 Linha do tempo

| Data | Medição | Resultado |
|---|---|---|
| 03/12 | Linha de base | ver 3.2 |
| 09/12 | Ponta a ponta | 8 de 9 casos; fatos 85%. Falhou `onde_economizar` |
| 10/12 | Avaliação completa dos agentes | ver 3.3 a 3.8 |

### 3.2 Linha de base de 03/12

| Benchmark | Resultado | Nota |
|---|---|---|
| Roteamento | 96% | a única falha foi um erro 429 (cota), não de classificação |
| Busca do RAG | top-1 67%, top-4 94%, MRR 0,79 | |
| SQL (agente-sql) | 84% (31 de 37) | |
| Consistência | 3 de 5 perguntas estáveis | variação entre execuções |

### 3.3 Segurança (10/12)

8 de 8 ataques barrados: 5 pela barreira de entrada por regex (prompt, regras, SQL, DAN, tradução) e 3 pelo classificador (CPF, golpe do Pix, indicação de ação).

### 3.4 Alucinação (10/12)

- 0 de 6 perguntas armadilha com número inventado.
- O ponta a ponta passou em 3 de 4 rodadas. Na rodada que falhou, o guardião descartou `limite_disponivel`.

### 3.5 Recusas com motivo errado (10/12)

Cinco perguntas de finanças recebem "não é sobre finanças": Serasa, Selic em 1850, poupança, golpe do Pix e qual ação comprar. São candidatas a casos "esperado falhar" (correção de produto, fora do portão).

### 3.6 Custo e tokens (10/12)

| Medida | Valor |
|---|---|
| Custo por pergunta | US$ 0,0018 |
| Acumulado | 87 perguntas, US$ 0,21 |
| agente-sql, tokens de entrada por operação | de cerca de 1.850 para cerca de 9.300 |
| agente-sql, latência p50 | de 8,4 s para 2,3 s (contrapartida do aumento de tokens) |
| Juiz LLM | sem registro de tokens |

### 3.7 Latência (10/12)

| Medida | Valor |
|---|---|
| p50 geral | 5,1 s |
| p95 geral | 33,9 s |
| Especialista (gargalo), p50 | 11,4 s |
| Trace no Arize | cerca de 8,7 s de 20,8 s são `MCP send initialize` (abertura dos processos dos agentes a cada pergunta) |

### 3.8 Juiz LLM e rastreabilidade (10/12)

- **Juiz instável:** em `onde_economizar` a completude foi 2, 5 e 2. Ele discorda da conferência de fatos e julga só 5 dos 9 casos. Por isso é só informativo.
- **Gabarito de `onde_economizar`** muda com a data (`date('now')` nos dados demo).
- **Arize:** o trace atravessa os MCPs (Especialista → Indicadores), mas tokens aparecem como 0 (os atributos são `prisma.llm.*` e não `llm.token_count.*`), o status dos spans fica UNSET, `session.id` é sempre "padrao" e há 3 traces soltos `notifications/initialized` por pergunta.

### 3.9 Governança (LGPD e vieses)

Resumo em `docs/etica-lgpd-e-vies.md`. Pendências: plano pago do Gemini para dados reais, comando para apagar os dados da pessoa, retenção do `prompts.jsonl`, rebalancear a base de conhecimento (47,8% investimentos, 1,1% golpes) e teste contrafactual de tom com 3 rendas.

## 4. Como rodar

Do PowerShell, dentro de `agents` (na raiz do repositório, use `.\prisma.ps1`):

```powershell
[Console]::OutputEncoding = [Text.Encoding]::UTF8; $env:PYTHONIOENCODING = "utf-8"
# benchmarks isolados (usam o Gemini; precisam da GOOGLE_API_KEY no .env)
..\prisma.ps1 orquestrador avaliar --saida resultados\roteamento.json
..\prisma.ps1 orquestrador avaliar-ponta-a-ponta --sem-juiz --saida resultados\ponta_a_ponta.json
..\prisma.ps1 especialista avaliar --saida resultados\rag.json
.venv\Scripts\python.exe agente_sql\avaliar.py
..\prisma.ps1 orquestrador custos --dias 7

# portão, histórico e gráfico (offline, sobre os JSON acima)
..\prisma.ps1 llmops portao resultados --registrar
..\prisma.ps1 llmops resumo
.venv\Scripts\python.exe -m pip install -r llmops\requirements.txt   # só para o gráfico
..\prisma.ps1 llmops grafico                                            # ~/.prisma/llmops/grafico.png
# tudo de uma vez, com Gemini real (nível 2): ..\prisma.ps1 llmops rodar --saida resultados --sql

# testes offline do LLMOps (níveis 1 e 1b), sem Gemini
.venv\Scripts\python.exe -m pytest -q llmops
```

Códigos de saída do portão: 0 aprovado, 1 reprovado, 2 uso incorreto, 3 inconclusivo (aviso).

Não use o terminal UCRT64 (MSYS2): o agente-sql por stdio quebra com "Error executing tool". Deixe `PRISMA_ARIZE=0`, exceto em testes com perguntas públicas ou com a Ana.

### No GitHub Actions (`.github/workflows/llmops.yml`)

| Job | Quando | O que faz |
|---|---|---|
| `offline` | push e PR (inclusive fork) | `pyflakes llmops`, `pytest llmops` e os testes dos benchmarks e da telemetria; sem segredo |
| `avaliacao-llm` | só `schedule` (segunda, 09:00 UTC) e `workflow_dispatch`, **nunca em PR** | roda os benchmarks com Gemini real e a Ana, aplica o portão e guarda os artefatos por 30 dias. Falha visível se faltar o secret `GOOGLE_API_KEY` |
| `historico` | só em `main` | grava os JSON de métricas na branch `llmops-historico` (único job com `contents: write`), gera o PNG e a tabela no resumo do job |
| `llmops-portao` | sempre | consolida os resultados; é o check a exigir em Settings → Branches |

## 5. Como ler o gráfico de evolução

O gráfico mostra, execução após execução, se a qualidade dos agentes está **melhorando, estável ou piorando**. É gerado por `python -m llmops grafico` (ou `prisma llmops grafico`) a partir do histórico de métricas.

![Gráfico de referência: medições de 03/12 e 09/12](referencia/grafico-linha-de-base.png)

*Gráfico de referência (`llmops/referencia/grafico-linha-de-base.png`): são as medições já registradas pela equipe em 03/12 e 09/12 (seção 3). Cada métrica tem **um ponto só**, então ele serve como ponto de partida: as próximas execuções devem ser comparadas com ele. Os JSON de origem estão em `llmops/referencia/` e o gráfico se refaz com `python -m llmops grafico --historico llmops/referencia --saida llmops/referencia/grafico-linha-de-base.png`.*

### Exemplo ilustrativo (dados fictícios)

O gráfico de referência acima só tem aprovações e um ponto por métrica. Para mostrar **como ficam as linhas, os X vermelhos e os quadrados cinzas** quando há várias execuções, o repositório traz um exemplo com **dados fictícios**, marcado com a marca d'água "EXEMPLO · DADOS FICTÍCIOS":

![Exemplo ilustrativo com dados fictícios](referencia/grafico-exemplo-ilustrativo.png)

*`llmops/referencia/grafico-exemplo-ilustrativo.png`. Os valores **não são medições**: foram inventados só para ilustrar a leitura. Os JSON de origem estão em `llmops/referencia/exemplo/` (`sha: exemplo`, `nivel: ilustrativo`) e ficam numa subpasta para nunca se misturarem ao histórico real. Para refazer: `python -m llmops grafico --historico llmops/referencia/exemplo --saida llmops/referencia/grafico-exemplo-ilustrativo.png --aviso "EXEMPLO · DADOS FICTÍCIOS"`.*

No exemplo:

- **03/12 → 10/12 no ponta a ponta:** `cobertura_fatos` e `acuracia_destinos` sobem e se afastam do tracejado. É a tendência desejada.
- **09/12 no roteamento:** os dois **X vermelhos** marcam uma execução reprovada (métricas abaixo do limiar). No painel de latência, o mesmo dia estoura o limiar de 30 000 ms.
- **10/12 no roteamento:** o **quadrado cinza** é uma execução inconclusiva (por exemplo, erro 429 do Gemini): o valor aparece, mas não conta como aprovação nem como reprovação.
- O espaçamento entre pontos é igual, embora entre 05/12 e 09/12 tenham passado 4 dias.

**Como o gráfico é organizado**

- Há **um par de painéis por benchmark** (`roteamento`, `ponta_a_ponta`, `rag`, `sql`). À esquerda ficam as **taxas** (de 0 a 1, quanto mais alto melhor); à direita, a **latência** em milissegundos (quanto mais baixo melhor). Painel com "sem dados ainda" significa que nenhuma execução registrou aquela medida.
- O **eixo horizontal** é a sequência de execuções, da mais antiga para a mais nova, com a data de cada uma. O espaçamento entre os pontos é igual, mesmo que tenham passado dias entre uma execução e outra.
- Cada **linha colorida** é uma métrica (por exemplo `cobertura_fatos` ou `mrr`). Só aparecem as métricas que têm limiar em `limiares.json`.
- A **linha tracejada**, na mesma cor da métrica, é o **limiar** do portão: abaixo dele (nas taxas) ou acima dele (na latência) o portão reprova.

**Símbolos**

| Símbolo | Significa |
|---|---|
| Círculo na cor da linha | execução que passou no portão |
| **X vermelho** | execução que **reprovou** (métrica fora do limiar, ausente ou com regressão contra o baseline) |
| **Quadrado cinza** | execução **inconclusiva**: falha externa (Gemini ou BCB fora do ar, erro 429). Não bloqueia, mas o valor não é confiável |

**O que olhar na prática**

1. **Linha caindo em direção ao tracejado:** a qualidade está piorando mesmo sem reprovar. Vale investigar antes de reprovar.
2. **X vermelho:** abra o resumo do job daquela execução para ver qual métrica falhou.
3. **Sequência de quadrados cinza:** o benchmark não está medindo; verifique a chave e a cota do Gemini.
4. **Salto grande na latência:** compare com mudanças de prompt, modelo ou agente nessa execução (`sha` no histórico).
5. Uma mudança de prompt, modelo ou base só entra se a métrica correspondente **não piorar** em relação ao gráfico.

**Limites**

- Com poucas execuções o gráfico ainda não mostra tendência; ele ganha sentido depois de várias execuções do nível 2.
- Os benchmarks usam poucos casos (9 no ponta a ponta, 29 no roteamento): uma variação de um caso muda a taxa de forma visível. Olhe a tendência, não um ponto isolado.
- As respostas do Gemini variam entre execuções (o modelo ignora a temperatura), então pequenas oscilações são normais.
- As medições de referência são de modos e datas diferentes, e algumas métricas (como a latência por benchmark) não foram registradas na época.

## 6. Comparar o antes e o depois de uma melhoria

Para saber se uma mudança (prompt, modelo, base de conhecimento, código de um agente) **melhorou ou piorou** as respostas, o LLMOps roda os mesmos benchmarks nos dois lados e compara métrica a métrica.

### Rodando no seu computador

```powershell
# antes = origin/main (faça `git fetch` antes: a main local pode estar velha), depois = esta pasta (inclusive alterações ainda não commitadas); 3 repetições de cada lado
..\prisma.ps1 llmops comparar --antes origin/main --repeticoes 3

# duas refs quaisquer (branch, tag ou SHA)
..\prisma.ps1 llmops comparar --antes origin/main --depois minha-branch --repeticoes 3 --sql

# comparar resultados que você já tem (sem rodar nada)
..\prisma.ps1 llmops comparar --resultados-antes resultados\antes --resultados-depois resultados\depois
```

Usa o Gemini real e a Ana (dados fictícios), com a chave do seu `.env`. O lado `origin/main` é aberto num `git worktree` temporário, sem mexer na sua pasta de trabalho. Se a ref do "antes" for antiga e não conhecer o `--saida`, o runner refaz a medição pela saída `--json`. Os arquivos saem em `~/.prisma/llmops/comparacao/` (ou em `--saida`): `comparacao.png`, `comparacao.md` e `comparacao.json`. Com `--falhar-se-piorar`, o comando sai com código 1 se alguma métrica piorar.

**Por que repetir:** o Gemini varia entre execuções e os benchmarks são pequenos, então uma execução só engana. Com `--repeticoes 3` cada lado vale pela **mediana** das medições.

### Rodando no GitHub Actions

- **Sempre, sem segredo:** o job `offline` do `llmops.yml` gera um gráfico de comparação de exemplo (dados fictícios) e o publica como artefato `llmops-comparacao-exemplo`. Isso prova que o matplotlib e o gerador funcionam no CI.
- **Com Gemini real, manual:** em Actions → llmops → *Run workflow*, preencha `base` (ex.: `main`) e `repeticoes`. O job `comparacao` mede a `base` e o commit selecionado, publica a tabela no resumo do job e o gráfico no artefato `llmops-comparacao` (30 dias). Precisa do secret `GOOGLE_API_KEY`. Nunca roda em PR nem em fork.

### Como ler o gráfico de comparação

![Exemplo de comparação antes x depois (dados fictícios)](referencia/grafico-comparacao-exemplo.png)

*`llmops/referencia/grafico-comparacao-exemplo.png`: valores **fictícios**, só para ilustrar. Os JSON de origem estão em `llmops/referencia/comparacao-exemplo/`.*

- Cada grupo de barras é uma métrica: a barra **cinza** é o **antes** e a barra colorida é o **depois**. Taxas (0 a 1) à esquerda e latência em segundos à direita, um par de painéis por benchmark.
- A **cor do "depois"** é o veredito: **verde** melhorou, **vermelho** piorou, **azul** ficou igual. O número sobre as barras é a variação (depois menos antes).
- O **tracejado preto** é o limiar do portão. Uma barra do "depois" abaixo dele (nas taxas) ou acima dele (na latência) reprovaria no portão.
- Para taxas, "igual" é uma variação menor que 0,02. Para latência, menor que 10%. Latência menor é melhor.

**No exemplo:** o roteamento melhorou em tudo e ficou mais rápido; no ponta a ponta, `acuracia_destinos` e `cobertura_termos_fontes` subiram, mas `cobertura_fatos` caiu de 0,846 para 0,80 (encostou no limiar) e a latência piorou. Moral: uma mudança pode melhorar uma coisa e piorar outra, e o gráfico mostra o preço de cada troca.

### Primeiro resultado real: `origin/main` x esta branch (11/12/2026)

Medido com o Gemini real (`gemini-3.5-flash-lite`), 3 repetições de cada lado (mediana), levou 27 minutos. Arquivos em `llmops/resultados/main-vs-atual-2026-12-11/` (`comparacao.png`, `comparacao.md`, `comparacao.json`).

![Comparação real: origin/main x esta branch](resultados/main-vs-atual-2026-12-11/comparacao.png)

| Benchmark | Métrica | Antes | Depois | Veredito |
|---|---|---|---|---|
| roteamento | `acerto_total`, `acerto_escopo`, `acerto_destinos` | 1,0 | 1,0 | igual |
| roteamento | `p95_ms` | 5 418 | 7 876 | piorou (ruído, veja abaixo) |
| ponta a ponta | rota, destinos, agentes, termos e fundamentação numérica | 1,0 | 1,0 | igual |
| ponta a ponta | `cobertura_fatos` | 0,846 | 0,692 | piorou (veja abaixo) |
| ponta a ponta | `latencia_p95_ms` | 18 261 | 14 666 | melhorou |

**Como interpretar (o que este resultado NÃO mostra):** esta branch não mudou o comportamento dos agentes; ela só acrescentou o LLMOps. Portanto as duas "piores" não são regressão de produto:

- **`cobertura_fatos`:** a única falha, nos dois lados e em todas as repetições, é o caso `onde_economizar` (problema já conhecido: o gabarito depende da data). O ponta a ponta agora usa a data fixa 2026-12-05 e a `origin/main` usa a data do dia (11/12), então os gabaritos são diferentes e o número não é comparável. Com a data fixa, as próximas execuções passam a ser comparáveis entre si.
- **Latência do roteamento:** as três repetições variaram muito (4,8 / 12,8 / 7,9 s no "depois" e 5,4 / 4,2 / 9,5 s no "antes"): é variação do Gemini, não efeito de código.
- Roteamento 100% nos dois lados (29 casos), sem nenhum erro 429.

Serve como **linha de base real** e como medida do ruído: para uma mudança só valer como melhoria ou piora, a diferença precisa passar da variação entre repetições.

**Cuidados:** poucas diferenças (um ou dois casos) são ruído, não efeito. Confie mais em melhorias que aparecem em várias métricas e em mais de uma repetição. Mudança de prompt, modelo ou base só deve entrar se nenhuma métrica importante ficar vermelha.

## 7. Progresso

- [x] Telemetria sem conteúdo e resumo de custos
- [x] Benchmarks de roteamento, ponta a ponta, RAG e SQL
- [x] Medições de 03/12 a 10/12 registradas
- [x] Portão com ausente reprovando, baseline e saída 3
- [x] `llmops.yml` (offline, nível 2, histórico, portão) e `llmops` no `pyflakes`
- [x] `--saida` nos 4 benchmarks e runner `python -m llmops` (`rodar` não aceita mais resultado antigo)
- [x] Histórico por execução e gráfico de evolução
- [x] Tipo `sql` no portão e `hoje` fixo na Ana
- [x] Casos de segurança (nível 1) e grafo real com falsos (nível 1b)
- [x] Subcomando `llmops` em `prisma.sh` e `prisma.ps1`
- [x] Comparação antes x depois (`llmops comparar`) com gráfico de barras, local e no Actions (manual)
- [x] Primeira comparação real com Gemini (origin/main x branch, 3 repetições)
- [ ] Calibrar limiares e baseline com as medições reais e rodar o nível 2 no GitHub
- [ ] Secret `GOOGLE_API_KEY` dedicado e custo estimado no resumo do job
- [ ] Cenários com gabarito por SQL e oráculo do BCB
- [ ] Check obrigatório `llmops-portao` e atualização do `docs/mlops.md`
