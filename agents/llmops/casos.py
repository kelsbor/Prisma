"""Carrega os casos versionados de llmops/casos/*.jsonl."""

import json
from pathlib import Path

PASTA = Path(__file__).with_name("casos")


def carregar(nome: str, tipo: str | None = None) -> list[dict]:
    linhas = (PASTA / nome).read_text(encoding="utf-8").splitlines()
    casos = [json.loads(li) for li in linhas if li.strip()]
    return [c for c in casos if tipo is None or c["tipo"] == tipo]
