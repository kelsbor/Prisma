"""Avaliação do roteamento do orquestrador: o classificador (Gemini) decide o escopo e os agentes certos?

    python -m orquestrador avaliar [--json] [--pausa S]       (./prisma.sh orquestrador avaliar)

Roda só a etapa "classificar" (não chama os agentes) sobre orquestrador/casos_roteamento.jsonl e mede:
acerto do escopo (finanças, fora do escopo, conversa), acerto dos destinos (dados, conceitos, indicadores),
acerto de usar_meus_dados quando o caso define, e a latência. Cada chamada também vai para a telemetria.
Rode de novo sempre que mudar o prompt do classificador ou o modelo: é o teste de regressão do roteamento.

O Gemini gratuito limita as chamadas por minuto (erro 429 RESOURCE_EXHAUSTED). Por isso a avaliação espera
PAUSA_S segundos entre um caso e outro (--pausa) e, se mesmo assim vier 429, espera o tempo que o Google
indica (retryDelay) ou ESPERA_429_S e tenta de novo, até TENTATIVAS_429 vezes. Um caso que não rodou
(429 persistente, timeout, resposta inválida) é falha de execução: fica de fora das porcentagens de acerto,
que contam só os casos que rodaram, e aparece à parte.
"""

import asyncio
import json
import re
import time
from datetime import date
from pathlib import Path

from comum import telemetria
from orquestrador.grafo import ORDEM, Classificacao, classificador_gemini

ARQUIVO = Path(__file__).with_name("casos_roteamento.jsonl")
HOJE = "2026-11-25"
PAUSA_S = 4.0          # entre um caso e outro
ESPERA_429_S = 30.0    # quando o erro 429 não diz quanto esperar
TENTATIVAS_429 = 3     # novas tentativas depois de um 429


def carregar(arquivo: Path = ARQUIVO) -> list[dict]:
    return [json.loads(li) for li in arquivo.read_text(encoding="utf-8").splitlines() if li.strip()]


def _destinos(c: Classificacao) -> list[str]:
    """Os mesmos destinos que o grafo usaria (ordem fixa; finanças sem destino vira conceitos)."""
    if c.escopo != "financas":
        return []
    return [d for d in ORDEM if d in c.destinos] or ["conceitos"]


def _e_limite_de_uso(e: Exception) -> bool:
    """429 do Gemini: vem como google.genai ClientError (code 429) ou embrulhado pelo LangChain (só no texto)."""
    return getattr(e, "code", None) == 429 or "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)


def _espera_429(e: Exception) -> float:
    """Segundos indicados no retryDelay do erro do Google (ex.: 'retryDelay': '23s'), ou ESPERA_429_S."""
    m = re.search(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", str(e))
    return float(m.group(1)) if m else ESPERA_429_S


async def _classificar(classificador, pergunta: str, hoje: str, esperar, tentativas: int):
    """Chama o classificador; em 429, espera e tenta de novo. Devolve (classificação ou None, erro ou None,
    ms da última chamada, sem contar as esperas, e quantas novas tentativas houve)."""
    for tentativa in range(tentativas + 1):
        inicio = time.perf_counter()
        try:
            c = Classificacao.model_validate(await classificador(pergunta, "", hoje))
            return c, None, round((time.perf_counter() - inicio) * 1000), tentativa
        except Exception as e:
            ms = round((time.perf_counter() - inicio) * 1000)
            if not _e_limite_de_uso(e) or tentativa == tentativas:
                return None, f"{type(e).__name__}: {e}"[:160], ms, tentativa
            await esperar(_espera_429(e))


def _taxa(linhas: list[dict], campo: str) -> float | None:
    return round(sum(li[campo] for li in linhas) / len(linhas), 3) if linhas else None


async def avaliar(casos: list[dict] | None = None, classificador=None, hoje: str = HOJE,
                  pausa: float = PAUSA_S, esperar=asyncio.sleep, tentativas: int = TENTATIVAS_429) -> dict:
    """`esperar` faz as pausas (entre casos e depois de um 429); os testes trocam por uma que não dorme."""
    casos = casos if casos is not None else carregar()
    classificador = classificador or classificador_gemini()
    linhas = []
    for i, caso in enumerate(casos):
        if i and pausa > 0:
            await esperar(pausa)
        c, erro, ms, novas = await _classificar(classificador, caso["pergunta"], hoje, esperar, tentativas)
        linha = {"pergunta": caso["pergunta"], "ms": ms, "erro": erro, "novas_tentativas": novas,
                 "escopo_esperado": caso["escopo"], "destinos_esperados": caso["destinos"]}
        if c is not None:
            destinos = _destinos(c)
            aceitos = [sorted(caso["destinos"])] + [sorted(a) for a in caso.get("aceita", [])]
            linha.update(escopo=c.escopo, destinos=destinos, escopo_ok=c.escopo == caso["escopo"],
                         destinos_ok=sorted(destinos) in aceitos)
            if "usar_meus_dados" in caso:
                linha["usar_meus_dados_ok"] = c.usar_meus_dados == caso["usar_meus_dados"]
            linha["ok"] = linha["escopo_ok"] and linha["destinos_ok"] and linha.get("usar_meus_dados_ok", True)
        else:     # falha de execução: não há roteamento para julgar
            linha.update(escopo=None, destinos=[], escopo_ok=None, destinos_ok=None, ok=None)
        linhas.append(linha)
    rodaram = [li for li in linhas if li["erro"] is None]
    falhas = [li for li in linhas if li["erro"] is not None]
    ms = sorted(li["ms"] for li in rodaram)
    com_dados = [li for li in rodaram if "usar_meus_dados_ok" in li]
    resultado = {
        "casos": len(linhas),
        "casos_avaliados": len(rodaram),
        "acerto_total": _taxa(rodaram, "ok"),
        "acerto_escopo": _taxa(rodaram, "escopo_ok"),
        "acerto_destinos": _taxa(rodaram, "destinos_ok"),
        "acerto_usar_meus_dados": _taxa(com_dados, "usar_meus_dados_ok"),
        "falhas_de_execucao": len(falhas),
        "falhas": [{"pergunta": li["pergunta"], "erro": li["erro"]} for li in falhas],
        "novas_tentativas_429": sum(li["novas_tentativas"] for li in linhas),
        "p50_ms": ms[len(ms) // 2] if ms else None,
        "p95_ms": ms[min(len(ms) - 1, round(0.95 * (len(ms) - 1)))] if ms else None,
        "pausa_s": pausa,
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


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x:.0%}"


def imprimir(r: dict) -> None:
    for li in r["linhas"]:
        if li["erro"]:
            print(f"  [FALHA] {li['ms'] / 1000:4.1f} s  {li['pergunta']}  → {li['erro']}")
            continue
        marca = "ok   " if li["ok"] else "ERRO "
        detalhe = "" if li["ok"] else (
            f"  → escopo {li['escopo']} (esperado {li['escopo_esperado']}), destinos {li['destinos']} "
            f"(esperado {li['destinos_esperados']})"
            + ("" if li.get("usar_meus_dados_ok", True) else ", usar_meus_dados errado"))
        repetiu = f"  ({li['novas_tentativas']}× de novo após 429)" if li["novas_tentativas"] else ""
        print(f"  [{marca}] {li['ms'] / 1000:4.1f} s  {li['pergunta']}{detalhe}{repetiu}")
    print(f"\nAcerto total: {_pct(r['acerto_total'])} de {r['casos_avaliados']} casos que rodaram "
          f"(de {r['casos']}) · escopo {_pct(r['acerto_escopo'])} · destinos {_pct(r['acerto_destinos'])}"
          + (f" · usar_meus_dados {_pct(r['acerto_usar_meus_dados'])}"
             if r["acerto_usar_meus_dados"] is not None else ""))
    if r["p50_ms"] is not None:
        print(f"Latência p50 {r['p50_ms'] / 1000:.1f} s, p95 {r['p95_ms'] / 1000:.1f} s · "
              f"novas tentativas após 429: {r['novas_tentativas_429']}")
    if r["falhas"]:
        print(f"Falhas de execução ({r['falhas_de_execucao']}, fora das porcentagens):")
        for f in r["falhas"]:
            print(f"  - {f['pergunta']}: {f['erro']}")
    else:
        print("Falhas de execução: 0")
