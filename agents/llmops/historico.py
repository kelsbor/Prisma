"""Histórico das execuções: um JSON só com métricas por benchmark (RF-21, D20).

Nada de texto livre: só data, SHA, branch, nível, tipo, status e as métricas numéricas do resultado.
Por padrão grava em ~/.prisma/llmops/historico/ (ou em $PRISMA_DIR/llmops/historico/).
No GitHub Actions, o job `historico` copia esses arquivos para a branch `llmops-historico`.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

VERSAO = 1
STATUS = {0: "aprovado", 1: "falhou", 3: "inconclusivo"}


def pasta_padrao() -> Path:
    base = Path(os.getenv("PRISMA_DIR") or Path.home() / ".prisma").expanduser()
    return base / "llmops" / "historico"


def metricas_numericas(resultado: dict) -> dict:
    return {k: v for k, v in resultado.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and not k.startswith("_")}


def registro(tipo: str, resultado: dict, codigo_gate: int, *, sha: str = "local", branch: str = "local",
             nivel: str = "2", quando: datetime | None = None) -> dict:
    quando = (quando or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {
        "versao": VERSAO,
        "quando": quando.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sha": sha[:40],
        "branch": branch,
        "nivel": nivel,
        "tipo": tipo,
        "status": STATUS.get(codigo_gate, "falhou"),
        "metricas": metricas_numericas(resultado),
    }


def gravar(reg: dict, pasta: Path | None = None) -> Path:
    pasta = Path(pasta or pasta_padrao())
    pasta.mkdir(parents=True, exist_ok=True)
    nome = f"{reg['quando'].replace('-', '').replace(':', '')}-{reg['sha'][:7]}-{reg['tipo']}.json"
    caminho = pasta / nome
    caminho.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return caminho


def carregar(pasta: Path | None = None, ultimas: int | None = None) -> list[dict]:
    pasta = Path(pasta or pasta_padrao())
    if not pasta.is_dir():
        return []
    regs = []
    for arq in pasta.glob("*.json"):
        if arq.name == "indice.json":
            continue
        try:
            dado = json.loads(arq.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(dado, dict) and dado.get("versao") == VERSAO and "metricas" in dado:
            regs.append(dado)
    regs.sort(key=lambda r: (r["quando"], r["tipo"]))
    return regs[-ultimas:] if ultimas else regs


def atualizar_indice(pasta: Path) -> Path:
    pasta = Path(pasta)
    nomes = sorted(p.name for p in pasta.glob("*.json") if p.name != "indice.json")
    indice = pasta / "indice.json"
    indice.write_text(json.dumps({"versao": VERSAO, "arquivos": nomes}, indent=2) + "\n", encoding="utf-8")
    return indice
