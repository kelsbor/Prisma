"""Testes do agente-sql (código em projeto_agentes/agente_sql).

Põe a pasta do agente-sql no sys.path (os módulos são importados pelo nome: agente, guardas, metricas...) e
garante que os testes nunca leiam o .env de verdade: o tests/conftest.py já aponta o PRISMA_ENV_FILE para um
arquivo que não existe; se faltar ou apontar para um arquivo existente, usa /nao-existe.env (como no CI antigo).
"""

import os
import sys
from pathlib import Path

PASTA_SQL = Path(__file__).resolve().parents[2] / "agente_sql"
if str(PASTA_SQL) not in sys.path:
    sys.path.insert(0, str(PASTA_SQL))

if not os.environ.get("PRISMA_ENV_FILE") or Path(os.environ["PRISMA_ENV_FILE"]).exists():
    os.environ["PRISMA_ENV_FILE"] = "/nao-existe.env"
