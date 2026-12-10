"""Configuração do agente-sql.

Ordem: 1) config.json nesta pasta (o jeito original); 2) o .env ÚNICO do projeto
(../projeto_agentes/.env, ou o arquivo em PRISMA_ENV_FILE) e as variáveis de ambiente.
Assim o agente-sql usa a mesma chave do Gemini e o mesmo banco do app que o resto do Prisma.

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
    arquivo_json = PASTA / "config.json"
    env_file = Path(os.getenv("PRISMA_ENV_FILE") or PASTA.parent / "projeto_agentes" / ".env").expanduser()
    env = {**_ler_env(env_file), **{k: v for k, v in os.environ.items() if v}}   # o ambiente tem prioridade
    pasta_dados = Path(env.get("PRISMA_DIR") or Path.home() / ".prisma").expanduser()
    banco = Path(env.get("PRISMA_APP_DB") or pasta_dados / "app" / "prisma.db").expanduser()
    configuracao = json.loads(arquivo_json.read_text(encoding="utf-8")) if arquivo_json.exists() else {}
    banco_legado = configuracao.get("banco")
    if banco_legado:
        caminho_legado = Path(banco_legado).expanduser()
        if not caminho_legado.is_absolute():
            caminho_legado = PASTA / caminho_legado
        if caminho_legado.resolve() != banco.resolve():
            print("[agente-sql] Ignorando 'banco' de config.json para usar o banco compartilhado "
                  f"PRISMA_APP_DB: {banco}.", file=sys.stderr, flush=True)
    configuracao.update({
        "gemini_api_key": env.get("GOOGLE_API_KEY") or configuracao.get("gemini_api_key", ""),
        "gemini_model": env.get("GEMINI_MODEL") or configuracao.get("gemini_model") or "gemini-flash-lite-latest",
        "pluggy_client_id": env.get("PLUGGY_CLIENT_ID") or configuracao.get("pluggy_client_id", ""),
        "pluggy_client_secret": env.get("PLUGGY_CLIENT_SECRET") or configuracao.get("pluggy_client_secret", ""),
        "pluggy_item_ids": ([i.strip() for i in env["PLUGGY_ITEM_IDS"].split(",") if i.strip()]
                            if env.get("PLUGGY_ITEM_IDS") else configuracao.get("pluggy_item_ids", [])),
        "banco": str(Path(banco).expanduser()),
    })
    return configuracao
