"""Configuração do agente-sql.

Fonte única: o .env do projeto (../projeto_agentes/.env, ou o arquivo em PRISMA_ENV_FILE) e as variáveis
de ambiente. Assim o agente-sql usa a mesma chave do Gemini e o mesmo banco que o resto do Prisma.
O config.json nesta pasta (o jeito antigo) só é lido quando não existe .env, e avisa que está sendo usado.

Variáveis do .env usadas:
  GOOGLE_API_KEY, GEMINI_MODEL                     -> gemini_api_key, gemini_model
  PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET            -> credenciais da Pluggy
  PLUGGY_ITEM_IDS (separados por vírgula)           -> pluggy_item_ids
  PRISMA_APP_DB (padrão ~/.prisma/app/prisma.db)    -> banco
"""

import json
import os
import sys
from pathlib import Path

PASTA = Path(__file__).parent


def _ler_env(arquivo: Path) -> dict:
    valores = {}
    if arquivo.exists():
        for linha in arquivo.read_text(encoding="utf-8-sig").splitlines():
            linha = linha.strip()
            if linha and not linha.startswith("#") and "=" in linha:
                k, v = linha.split("=", 1)
                valores[k.strip()] = v.strip().strip('"').strip("'")
    return valores


def carregar() -> dict:
    env_file = Path(os.getenv("PRISMA_ENV_FILE") or PASTA.parent / "projeto_agentes" / ".env").expanduser()
    arquivo_json = PASTA / "config.json"
    if not env_file.exists() and arquivo_json.exists():
        print(f"(usando {arquivo_json.name}: crie o .env do projeto em {env_file} para ter uma configuração só)",
              file=sys.stderr)
        return json.loads(arquivo_json.read_text(encoding="utf-8"))
    env = {**_ler_env(env_file), **{k: v for k, v in os.environ.items() if v}}   # o ambiente tem prioridade
    banco = env.get("PRISMA_APP_DB") or str(Path.home() / ".prisma" / "app" / "prisma.db")
    return {
        "gemini_api_key": env.get("GOOGLE_API_KEY", ""),
        "gemini_model": env.get("GEMINI_MODEL") or "gemini-flash-lite-latest",
        "pluggy_client_id": env.get("PLUGGY_CLIENT_ID", ""),
        "pluggy_client_secret": env.get("PLUGGY_CLIENT_SECRET", ""),
        "pluggy_item_ids": [i.strip() for i in env.get("PLUGGY_ITEM_IDS", "").split(",") if i.strip()],
        # caminho relativo vale a partir da pasta do .env, como no resto do Prisma (comum/config.py)
        "banco": str((env_file.parent / Path(banco).expanduser()).resolve()),
    }
