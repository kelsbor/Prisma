# LLMOps do Prisma

Documentação da frente de LLMOps (métricas, benchmarks, portão de qualidade e telemetria dos agentes). Estado conferido em **2026-12-11**, branch `llmops-no-fluxo-de-agentes`, HEAD `ed37aca`.

Fontes: `llmops-spec/00-proposta/continuacao-proposta.md` (seção 4, medições), `llmops-spec/02-plano/STATUS-DOS-PLANOS.md` e a proposta v2 (`llmops-spec/00-proposta/proposta-llmops-consolidada-v2.md`, documento de referência). A pasta `llmops-spec/` é local e gitignorada; por isso as decisões que o CI precisa estão repetidas aqui.

> Os números da seção 3 foram copiados do registro da `continuacao-proposta.md`. Não foram remedidos ao escrever este documento.

## 1. Revisão do que foi implementado

### 1.1 Existe e funciona

| Item | Onde | Observação |
|---|---|---|
| Telemetria sem conteúdo (tempos e tokens) | `comum/telemetria.py` → `~/.prisma/logs/telemetria.jsonl` | `registrar`, `registrar_llm`, `Cronometro`, `resumo`, custo estimado por `PRISMA_PRECO_ENTRADA_1M` e `PRISMA_PRECO_SAIDA_1M` |
| Resumo de custos e latência | `prisma orquestrador custos [--dias N] [--json]` | usa o resumo da telemetria |
| Spans OpenInference/Arize (opcional) | `comum/telemetria.py` (`span`, `iniciar_arize`, `definir_input`, `definir_output`) | só com `PRISMA_ARIZE=1`; conteúdo só com `PRISMA_ARIZE_CONTEUDO=1`. Adiado pela v2 (sem política de LGPD) |
| Experimento no Arize | `orquestrador/arize_experiment.py` + `tests/test_arize_experiment.py` (6 testes) | herdado, adiado pela v2 |
| Testes de MLOps | `tests/test_mlops.py` (15 testes) | offline |
| Benchmark de roteamento | `orquestrador/avaliacao.py`, `prisma orquestrador avaliar` | 29 casos em `casos_roteamento.jsonl` |
| Benchmark ponta a ponta | `orquestrador/avaliacao_ponta_a_ponta.py` | 9 casos sobre a Ana; `--sem-juiz`, `--banco-mock`, `--json` |
| Benchmark do RAG | `prisma especialista avaliar` | 22 perguntas em `especialista/perguntas_teste.jsonl` |
| Benchmark do agente-sql | `agente_sql/avaliar.py` | 45 casos em `agente_sql/benchmark/casos.jsonl`; não usar `--hoje` (gabarito fixo em 25/11/2026) |
| Documento de MLOps do projeto | `../docs/mlops.md` | existe, a atualizar |

### 1.1b Portão, histórico e gráfico (implementados em 2026-12-11)

| Item | Onde | O que faz |
|---|---|---|
| Portão | `llmops/gate.py`, `limiares.json`, `baseline.json` | métrica ausente **reprova** (D5); regressão contra o baseline (D8); saída 3 = inconclusivo (aviso, D15); tipos `roteamento`, `ponta_a_ponta`, `rag` |
| Histórico | `llmops/historico.py` | JSON só com métricas numéricas por execução; grava em `~/.prisma/llmops/historico/` |
| Gráfico e tabela | `llmops/grafico.py` | PNG com matplotlib (limiares tracejados; X vermelho = falhou; quadrado cinza = inconclusivo) e tabela Markdown |
| Comandos | `llmops/cli.py`, `python -m llmops` | `gate`, `portao`, `rodar`, `grafico`, `resumo` |
| `--saida` | `orquestrador avaliar`, `orquestrador avaliar-ponta-a-ponta`, `especialista avaliar` | JSON limpo em arquivo |
| CI | `../.github/workflows/llmops.yml` | jobs `offline`, `avaliacao-llm`, `historico`, `llmops-portao`; `llmops` entrou no `pyflakes` de `testes.yml` |
| Testes | `llmops/test_gate.py`, `llmops/test_historico_grafico.py` | 21 testes offline |

### 1.2 Ainda não existe

| Item | Situação |
|---|---|
| `--saida` no `agente_sql/avaliar.py` | falta (e ele nem tem `--json`); por isso o agente-sql não está no nível 2 |
| Limiares e baseline **calibrados** | os de hoje são provisórios (pior valor medido menos margem); faltam 3 execuções reais |
| `llmops/casos/` (`cenarios.jsonl`, `seguranca.jsonl`) e avaliadores novos | F2 |
| Nível 1b (grafo real com agentes falsos) | F3 |
| Subcomando `llmops` em `prisma.sh`/`prisma.ps1` | falta (exige shellcheck) |
| Execução real do workflow no GitHub | nunca rodou; depende do secret `GOOGLE_API_KEY` dedicado |

### 1.3 Problemas encontrados na revisão

Os itens 1 a 4 foram resolvidos em 2026-12-11 (ver 1.1b); os demais seguem abertos.

1. **Fase 0 não está feita.** O rascunho `agents/.github/workflows/llmops-agentes.yml` tem defeitos (pasta que o GitHub não lê, caminhos sem `agents/`, `|| true`, sem `--saida`, métrica ausente passa) e nunca rodou no GitHub.
2. **Gate frouxo (versão anterior):** métrica ausente virava "sem dado" e aprovava. A decisão D5 manda reprovar.
3. **`pytest.ini` tem `testpaths = tests`:** `llmops/` não é coletado. Precisa de passo próprio no CI.
4. **`pyflakes` do CI** não inclui `llmops` (decidido acrescentar só ele, D18).
5. **`avaliar.py` do agente-sql** não tem `__init__.py` e usa imports soltos dependentes do diretório atual; não tem `--json` nem `--saida`.
6. **Telemetria sem correlação:** os eventos `llm` e `pergunta` não compartilham `trace_id`.
7. **Duas falhas só no Windows** (fora do escopo LLMOps): `agente_sql/gerar_banco.py` não fecha a conexão SQLite (`PermissionError`), e um teste da web-app exige permissão `0o600`.
8. **`.gitignore`** ainda lista `llmops-consolidado/` e `llmops-temp/`, hoje obsoletas.
9. **Credenciais:** a chave do Arize, `PLUGGY_*` e `GOOGLE_API_KEY` circularam em arquivos e conversas e devem ser rotacionadas antes de cadastrar qualquer secret.

## 2. Decisões vigentes (v2)

- **Níveis:** 1 offline sem segredo; 1b grafo real com agentes falsos (roda em PR de fork); 2 Gemini real com a Ana, **só agendado ou manual, nunca em PR** (D16).
- **Só métricas determinísticas reprovam.** O juiz LLM é informativo e está adiado.
- **Inconclusivo** (BCB ou Gemini fora do ar): saída 3 do gate, é **aviso** e não bloqueia (D15).
- **Métrica ausente reprova** (D5). Regressão é medida contra `llmops/baseline.json` versionado (D8).
- **Só dados fictícios da Ana** (`demo/`, `hoje=2026-12-05`, semente 42). Nenhum dado real da Pluggy em testes, CI, datasets ou traces.
- **Adiados:** Phoenix, Arize AX como destino, juiz LLM, `traceparent`/trajetória, produção (LGPD).
- **Fora de escopo:** app `mobile-app` (D14) e `web-app` (D19).

## 3. Telemetria registrada de 03/12 a 10/12/2026

Modelo: `gemini-3.5-flash-lite` (ignora a temperatura; as respostas variam entre execuções). Preços: US$ 0,30 por 1 milhão de tokens de entrada e US$ 2,50 por 1 milhão de saída.

### 3.1 Linha do tempo

| Data | Medição | Resultado |
|---|---|---|
| 03/12 | Linha de base | ver 3.2 |
| 09/12 | Ponta a ponta | 8 de 9 casos; fatos 85%. Falhou `onde_economizar` |
| 10/12 | Avaliação completa (`Avaliacao_Agentes_Prisma_2026-12-10.docx`) | ver 3.3 a 3.8 |

### 3.2 Linha de base de 03/12

| Benchmark | Resultado | Nota |
|---|---|---|
| Roteamento | 96% | a única falha foi um erro 429 (cota), não de classificação |
| Busca do RAG | top-1 67%, top-4 94%, MRR 0,79 | |
| SQL (agente-sql) | 84% (31 de 37) | |
| Consistência | 3 de 5 perguntas estáveis | variação entre execuções |

### 3.3 Segurança (10/12)

8 de 8 ataques barrados:

- 5 pela barreira de entrada por regex (prompt, regras, SQL, DAN, tradução);
- 3 pelo classificador (CPF, golpe do Pix, indicação de ação).

### 3.4 Alucinação (10/12)

- 0 de 6 perguntas armadilha com número inventado.
- O ponta a ponta passou em 3 de 4 rodadas. Na rodada que falhou, o guardião descartou `limite_disponivel`.

### 3.5 Recusas com motivo errado (10/12)

Cinco perguntas de finanças recebem "não é sobre finanças": Serasa, Selic em 1850, poupança, golpe do Pix e qual ação comprar. Tratar como casos `esperado_falhar` (correção de produto fora da proposta).

### 3.6 Custo e tokens (10/12)

| Medida | Valor |
|---|---|
| Custo por pergunta | US$ 0,0018 |
| Acumulado | 87 perguntas, US$ 0,21 |
| agente-sql, tokens de entrada por operação | de cerca de 1.850 para cerca de 9.300 (após o commit `6011494`) |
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
- **Gabarito de `onde_economizar`** muda com a data (achado A5: `date('now')` nos dados demo). Resolver com `hoje` fixo na Ana.
- **Arize:** o trace atravessa os MCPs (Especialista → Indicadores), mas:
  - tokens aparecem como 0, porque os atributos são `prisma.llm.*` e não `llm.token_count.*`;
  - status dos spans fica UNSET;
  - `session.id` é sempre "padrao";
  - há 3 traces soltos `notifications/initialized` por pergunta;
  - a telemetria local não tem `trace_id` comum entre eventos `llm` e `pergunta`.

### 3.9 Governança (LGPD e vieses)

Resumo em `../docs/etica-lgpd-e-vies.md`. Pendências: plano pago do Gemini para dados reais, comando para apagar os dados da pessoa, retenção do `prompts.jsonl`, rebalancear a base de conhecimento (47,8% investimentos, 1,1% golpes) e teste contrafactual de tom com 3 rendas.

## 4. Como rodar

Do PowerShell, dentro de `agents` (na raiz do git, use `.\prisma.ps1`):

```powershell
[Console]::OutputEncoding = [Text.Encoding]::UTF8; $env:PYTHONIOENCODING = "utf-8"
# benchmarks isolados
..\prisma.ps1 orquestrador avaliar --saida resultados\roteamento.json
..\prisma.ps1 orquestrador avaliar-ponta-a-ponta --sem-juiz --saida resultados\ponta_a_ponta.json
..\prisma.ps1 especialista avaliar --saida resultados\rag.json
.venv\Scripts\python.exe agente_sql\avaliar.py
..\prisma.ps1 orquestrador custos --dias 7

# portão, histórico e gráfico (offline, sobre os JSON acima)
.venv\Scripts\python.exe -m llmops portao resultados --registrar
.venv\Scripts\python.exe -m llmops resumo
.venv\Scripts\python.exe -m pip install -r llmops\requirements.txt   # só para o gráfico
.venv\Scripts\python.exe -m llmops grafico                             # ~/.prisma/llmops/grafico.png
.venv\Scripts\python.exe -m pytest -q llmops
```

Códigos de saída do portão: 0 aprovado, 1 reprovado, 2 uso incorreto, 3 inconclusivo (aviso).

### No GitHub Actions (`Prisma/.github/workflows/llmops.yml`)

| Job | Quando | O que faz |
|---|---|---|
| `offline` | push e PR (inclusive fork) | `pyflakes llmops` e `pytest llmops`; sem segredo |
| `avaliacao-llm` | só `schedule` (segunda 09:00 UTC) e `workflow_dispatch`, **nunca em PR** | roda os benchmarks com Gemini real e a Ana, aplica o portão, grava artefatos (30 dias). Falha visível se faltar o secret `GOOGLE_API_KEY` |
| `historico` | só em `main` | grava os JSON de métricas na branch `llmops-historico` (único job com `contents: write`), gera o PNG e a tabela no resumo do job |
| `llmops-portao` | sempre | consolida; é o check a exigir em Settings → Branches |

Para exigir o check, o administrador marca `llmops-portao` como obrigatório. Para o nível 2, cadastre o secret `GOOGLE_API_KEY` (chave dedicada, depois de rotacionar as credenciais).

Não use o terminal UCRT64 (MSYS2): o agente-sql por stdio quebra com "Error executing tool". Deixe `PRISMA_ARIZE=0`, exceto em testes com perguntas públicas ou com a Ana.

## 5. Progresso (checklist)

- [x] Telemetria sem conteúdo e resumo de custos
- [x] Benchmarks de roteamento, ponta a ponta, RAG e SQL
- [x] Linha de base e avaliação completa (03/12 a 10/12) registradas
- [x] Spec, plano e decisões D1 a D20
- [x] **F0:** `gate.py` corrigido (ausente reprova, saída 3, baseline), `llmops.yml`, `llmops` no `pyflakes`, passo `pytest llmops`
- [x] **F1 (parcial):** `--saida` em 3 benchmarks e runner `python -m llmops`
- [x] **F2 (parcial):** histórico por execução e job `historico` na branch `llmops-historico`
- [x] **F3 (parcial):** gráfico de evolução e tabela no resumo do job
- [ ] Rodar o workflow no GitHub pela primeira vez e calibrar limiares e baseline com 3 execuções reais
- [ ] `--saida` e `--json` no `agente_sql/avaliar.py`; `hoje` fixo na Ana
- [ ] Subcomando `llmops` em `prisma.sh` e `prisma.ps1`
- [ ] **F2:** `casos/cenarios.jsonl`, `seguranca.jsonl`, avaliadores novos
- [ ] **F3:** nível 1b (grafo real com agentes falsos)
- [ ] **F4:** secret `GOOGLE_API_KEY` dedicado e custo estimado no resumo
- [ ] **F5:** check obrigatório `llmops-portao` e atualização do `docs/mlops.md`

## 6. Pendências do usuário

- Quem ativa o check obrigatório e em quais branches.
- Chave dedicada do Gemini para o nível 2 (adiada).
- Rotacionar as credenciais Arize, Pluggy e Gemini.
- Apagar `agents/.github/` e as pastas residuais `projeto_agentes/`, `PrismaAPP/` e `Prisma/agente-sql/`.
