# Testes

Rodam sem internet: índice, banco e token descartáveis (em uma pasta temporária), embeddings falsos e um Gemini falso. O `.env` real é ignorado.

```bash
./prisma.sh testes          # Windows: .\prisma.ps1 testes
```

| Arquivo | O que cobre |
|---|---|
| `test_orquestrador.py` | barreira de entrada, classificação e roteamento, chamadas em paralelo, guardião (R$ e %), síntese, histórico e agentes fora do ar |
| `test_especialista.py` | manutenção do índice (RAG), busca por palavras, avaliação da busca, resumo do mês, análise de onde economizar (recorrentes, juros e tarifas), formatação dos valores, dados fictícios da "Ana" e registro dos prompts |
| `test_mlops.py` | telemetria (tempos e tokens sem conteúdo, custo com preço do `.env`, métricas do agente-sql, desligar), chamadas ao Gemini com um Gemini falso e a avaliação do roteamento |
| `test_indicadores.py` | API do Banco Central simulada, cache, simulação do custo da dívida e teto do rotativo |
| `test_consultas.py` | Agente de Consultas com o código do PrismaAPP: filtro, validação do SQL, somente leitura e guardião do R$ (pulados se `../mobile-app/agent/src` não existir) |
| `test_agente_sql.py` | agente-sql: configuração pelo `.env` único, download da Pluggy simulado e compatibilidade do banco com o Consultas e o Especialista (pulados se `agente_sql/` não existir) |

`conftest.py` monta o ambiente isolado e o banco de teste com a mesma `vw_registers` do app (sem dados reais). Os testes do próprio agente-sql ficam em `agente_sql/` (guardas, métricas, download da Pluggy e benchmark) e rodam junto com os outros; o `agente_sql/conftest.py` põe o código de `../agente_sql` no caminho e garante que nenhum teste leia o `.env` de verdade.
