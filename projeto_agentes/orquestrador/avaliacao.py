"""Avaliação do roteamento do orquestrador: o classificador (Gemini) decide o escopo e os agentes certos?

    python -m orquestrador avaliar [--json]       (./prisma.sh orquestrador avaliar)

Roda só a etapa "classificar" (não chama os agentes) sobre orquestrador/casos_roteamento.jsonl e mede:
acerto do escopo (finanças, fora do escopo, conversa), acerto dos destinos (dados, conceitos, indicadores),
acerto de usar_meus_dados quando o caso define, e a latência. Cada chamada também vai para a telemetria.
Rode de novo sempre que mudar o prompt do classificador ou o modelo: é o teste de regressão do roteamento.
"""

import json
import time
from datetime import date
from pathlib import Path

from comum import telemetria
from orquestrador.grafo import ORDEM, Classificacao, classificador_gemini

ARQUIVO = Path(__file__).with_name("casos_roteamento.jsonl")
HOJE = "2026-11-25"


def carregar(arquivo: Path = ARQUIVO) -> list[dict]:
    return [json.loads(li) for li in arquivo.read_text(encoding="utf-8").splitlines() if li.strip()]


def _destinos(c: Classificacao) -> list[str]:
    """Os mesmos destinos que o grafo usaria (ordem fixa; finanças sem destino vira conceitos)."""
    if c.escopo != "financas":
        return []
    return [d for d in ORDEM if d in c.destinos] or ["conceitos"]


async def avaliar(casos: list[dict] | None = None, classificador=None, hoje: str = HOJE) -> dict:
    casos = casos if casos is not None else carregar()
    classificador = classificador or classificador_gemini()
    linhas = []
    for caso in casos:
        inicio = time.perf_counter()
        try:
            c = Classificacao.model_validate(await classificador(caso["pergunta"], "", hoje))
            erro = None
        except Exception as e:
            c, erro = None, f"{type(e).__name__}: {e}"[:160]
        ms = round((time.perf_counter() - inicio) * 1000)
        destinos = _destinos(c) if c else []
        aceitos = [sorted(caso["destinos"])] + [sorted(a) for a in caso.get("aceita", [])]
        linha = {"pergunta": caso["pergunta"], "ms": ms, "erro": erro,
                 "escopo_esperado": caso["escopo"], "escopo": c.escopo if c else None,
                 "destinos_esperados": caso["destinos"], "destinos": destinos,
                 "escopo_ok": bool(c) and c.escopo == caso["escopo"],
                 "destinos_ok": bool(c) and sorted(destinos) in aceitos}
        if "usar_meus_dados" in caso:
            linha["usar_meus_dados_ok"] = bool(c) and c.usar_meus_dados == caso["usar_meus_dados"]
        linha["ok"] = linha["escopo_ok"] and linha["destinos_ok"] and linha.get("usar_meus_dados_ok", True)
        linhas.append(linha)
    n = len(linhas) or 1
    ms = sorted(li["ms"] for li in linhas)
    com_dados = [li for li in linhas if "usar_meus_dados_ok" in li]
    resultado = {
        "casos": len(linhas),
        "acerto_total": round(sum(li["ok"] for li in linhas) / n, 3),
        "acerto_escopo": round(sum(li["escopo_ok"] for li in linhas) / n, 3),
        "acerto_destinos": round(sum(li["destinos_ok"] for li in linhas) / n, 3),
        "acerto_usar_meus_dados": (round(sum(li["usar_meus_dados_ok"] for li in com_dados) / len(com_dados), 3)
                                   if com_dados else None),
        "falhas_de_execucao": sum(1 for li in linhas if li["erro"]),
        "p50_ms": ms[len(ms) // 2] if ms else None,
        "p95_ms": ms[min(len(ms) - 1, round(0.95 * (len(ms) - 1)))] if ms else None,
        "data": date.today().isoformat(),
        "linhas": linhas,
    }
    telemetria.registrar_avaliacao("roteamento", resultado["casos"], {
        "routing_accuracy": resultado["acerto_total"],
        "scope_accuracy": resultado["acerto_escopo"],
        "destination_accuracy": resultado["acerto_destinos"],
        "execution_failures": resultado["falhas_de_execucao"],
    })
    return resultado


def imprimir(r: dict) -> None:
    for li in r["linhas"]:
        marca = "ok  " if li["ok"] else "ERRO"
        detalhe = "" if li["ok"] else (
            f"  → escopo {li['escopo']} (esperado {li['escopo_esperado']}), destinos {li['destinos']} "
            f"(esperado {li['destinos_esperados']})" + (f", {li['erro']}" if li["erro"] else "")
            + ("" if li.get("usar_meus_dados_ok", True) else ", usar_meus_dados errado"))
        print(f"  [{marca}] {li['ms'] / 1000:4.1f} s  {li['pergunta']}{detalhe}")
    print(f"\nAcerto total: {r['acerto_total']:.0%} de {r['casos']} casos · escopo {r['acerto_escopo']:.0%} · "
          f"destinos {r['acerto_destinos']:.0%}"
          + (f" · usar_meus_dados {r['acerto_usar_meus_dados']:.0%}" if r["acerto_usar_meus_dados"] is not None else ""))
    print(f"Falhas de execução: {r['falhas_de_execucao']} · latência p50 {r['p50_ms'] / 1000:.1f} s, "
          f"p95 {r['p95_ms'] / 1000:.1f} s")
