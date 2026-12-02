"""Telemetria do Prisma: latência, tokens e custo das chamadas ao Gemini, sem guardar conteúdo.

Cada evento vira uma linha em ~/.prisma/logs/telemetria.jsonl. Nunca entram o texto da pergunta, da
resposta ou dos dados da pessoa: só tempos, contagens de tokens, modelo, rota, destinos, resultado do
guardião e a versão (hash curto) do prompt usado. Desligue com PRISMA_TELEMETRIA=0.

Tipos de evento:
  - "llm": uma chamada ao Gemini (componente, etapa, modelo, prompt_versao, ms, tokens_entrada/saida, ok)
  - "pergunta": uma pergunta inteira no orquestrador (ms_total, tempos por etapa, rota, destinos, guardião)

O resumo (python -m orquestrador custos) junta esses eventos com as métricas que o agente-sql já grava em
../agente-sql/metricas.db. O custo só aparece se os preços estiverem no .env (PRISMA_PRECO_ENTRADA_1M e
PRISMA_PRECO_SAIDA_1M, em US$ por 1 milhão de tokens, conforme a tabela de preços do Gemini).
"""

import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from comum.config import DATA_DIR, RAIZ


def arquivo() -> Path:
    return DATA_DIR / "logs" / "telemetria.jsonl"


def ativa() -> bool:
    return (os.getenv("PRISMA_TELEMETRIA") or "1") != "0"


def versao_prompt(texto: str) -> str:
    """Hash curto do modelo do prompt: muda sempre que alguém edita o prompt (versionamento)."""
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()[:8]


def registrar(evento: dict) -> None:
    if not ativa():
        return
    try:
        caminho = arquivo()
        caminho.parent.mkdir(parents=True, exist_ok=True)
        linha = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **evento}
        with caminho.open("a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")
    except OSError:
        pass  # telemetria nunca derruba uma resposta


def tokens(mensagem) -> tuple[int | None, int | None]:
    """(entrada, saída) a partir da resposta do LangChain (usage_metadata), quando o provedor informa."""
    uso = getattr(mensagem, "usage_metadata", None) or {}
    return uso.get("input_tokens"), uso.get("output_tokens")


class Cronometro:
    def __init__(self):
        self.inicio = time.perf_counter()

    def ms(self) -> int:
        return round((time.perf_counter() - self.inicio) * 1000)


def registrar_llm(componente: str, etapa: str, modelo: str, prompt: str, ms: int, mensagem=None,
                  ok: bool = True, erro: str | None = None) -> None:
    entrada, saida = tokens(mensagem) if mensagem is not None else (None, None)
    registrar({"tipo": "llm", "componente": componente, "etapa": etapa, "modelo": modelo,
               "prompt_versao": versao_prompt(prompt), "ms": ms, "tokens_entrada": entrada,
               "tokens_saida": saida, "ok": ok, **({"erro": erro[:120]} if erro else {})})


# ------------------------------------------------------------------ resumo
def _ler(desde: datetime | None) -> list[dict]:
    caminho = arquivo()
    if not caminho.exists():
        return []
    eventos = []
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(linha)
        except json.JSONDecodeError:
            continue
        if desde is None or datetime.fromisoformat(e["ts"]) >= desde:
            eventos.append(e)
    return eventos


def _p(valores: list[float], q: float) -> float | None:
    if not valores:
        return None
    v = sorted(valores)
    return v[min(len(v) - 1, round(q * (len(v) - 1)))]


def _custo(entrada: int, saida: int) -> float | None:
    try:
        pe, ps = float(os.getenv("PRISMA_PRECO_ENTRADA_1M") or ""), float(os.getenv("PRISMA_PRECO_SAIDA_1M") or "")
    except ValueError:
        return None
    return round(entrada / 1e6 * pe + saida / 1e6 * ps, 6)


def _agente_sql(desde: datetime | None) -> dict | None:
    banco = RAIZ.parent / "agente-sql" / "metricas.db"
    if not banco.exists():
        return None
    try:
        with sqlite3.connect(f"file:{banco}?mode=ro", uri=True) as con:
            linhas = con.execute("SELECT iniciado_em, duracao_ms, tokens_entrada, tokens_saida, resultado "
                                 "FROM operacoes WHERE componente = 'agente'").fetchall()
    except sqlite3.Error:
        return None
    if desde is not None:
        linhas = [li for li in linhas if li[0] and datetime.fromisoformat(li[0]) >= desde]
    ms = [li[1] for li in linhas if li[1] is not None]
    return {"operacoes": len(linhas), "p50_ms": _p(ms, .5), "p95_ms": _p(ms, .95),
            "tokens_entrada": sum(li[2] or 0 for li in linhas), "tokens_saida": sum(li[3] or 0 for li in linhas),
            "sucesso": sum(1 for li in linhas if li[4] == "sucesso")}


def resumo(dias: int | None = None) -> dict:
    desde = datetime.now(timezone.utc) - timedelta(days=dias) if dias else None
    eventos = _ler(desde)
    perguntas = [e for e in eventos if e.get("tipo") == "pergunta"]
    llm = [e for e in eventos if e.get("tipo") == "llm"]

    etapas: dict[str, list[float]] = {}
    for e in perguntas:
        for etapa, ms in (e.get("tempos") or {}).items():
            etapas.setdefault(etapa, []).append(ms)
    rotas: dict[str, int] = {}
    for e in perguntas:
        rotas[e.get("rota") or "?"] = rotas.get(e.get("rota") or "?", 0) + 1
    guardiao = [g for e in perguntas for g in (e.get("guardiao") or {}).values()]

    por_componente: dict[str, dict] = {}
    for e in llm:
        chave = f"{e['componente']}/{e['etapa']}"
        c = por_componente.setdefault(chave, {"chamadas": 0, "falhas": 0, "ms": [], "tokens_entrada": 0,
                                              "tokens_saida": 0, "modelos": set(), "prompt_versoes": set()})
        c["chamadas"] += 1
        c["falhas"] += 0 if e.get("ok") else 1
        c["ms"].append(e["ms"])
        c["tokens_entrada"] += e.get("tokens_entrada") or 0
        c["tokens_saida"] += e.get("tokens_saida") or 0
        c["modelos"].add(e.get("modelo"))
        c["prompt_versoes"].add(e.get("prompt_versao"))
    componentes = {k: {"chamadas": v["chamadas"], "falhas": v["falhas"], "p50_ms": _p(v["ms"], .5),
                       "p95_ms": _p(v["ms"], .95), "tokens_entrada": v["tokens_entrada"],
                       "tokens_saida": v["tokens_saida"], "custo_usd": _custo(v["tokens_entrada"], v["tokens_saida"]),
                       "modelos": sorted(m for m in v["modelos"] if m),
                       "prompt_versoes": sorted(p for p in v["prompt_versoes"] if p)}
                   for k, v in sorted(por_componente.items())}

    sql = _agente_sql(desde)
    entrada = sum(c["tokens_entrada"] for c in componentes.values()) + (sql["tokens_entrada"] if sql else 0)
    saida = sum(c["tokens_saida"] for c in componentes.values()) + (sql["tokens_saida"] if sql else 0)
    total_ms = [e["ms_total"] for e in perguntas if e.get("ms_total") is not None]
    return {
        "periodo_dias": dias,
        "perguntas": len(perguntas),
        "latencia_pergunta": {"p50_ms": _p(total_ms, .5), "p95_ms": _p(total_ms, .95)},
        "latencia_por_etapa": {k: {"p50_ms": _p(v, .5), "p95_ms": _p(v, .95)} for k, v in sorted(etapas.items())},
        "rotas": rotas,
        "guardiao": {"conferidas": len(guardiao), "descartadas": guardiao.count("descartado")},
        "gemini": componentes,
        "agente_sql": sql,
        "tokens_total": {"entrada": entrada, "saida": saida},
        "custo_total_usd": _custo(entrada, saida),
        "custo_por_pergunta_usd": (round(_custo(entrada, saida) / len(perguntas), 6)
                                   if perguntas and _custo(entrada, saida) is not None else None),
    }


def imprimir(r: dict) -> None:
    def ms(v):
        return "—" if v is None else f"{v / 1000:.1f} s"
    periodo = f"últimos {r['periodo_dias']} dias" if r["periodo_dias"] else "todo o registro"
    print(f"Telemetria do Prisma ({periodo}) · {arquivo()}\n")
    lp = r["latencia_pergunta"]
    print(f"Perguntas no orquestrador: {r['perguntas']} · tempo total p50 {ms(lp['p50_ms'])}, p95 {ms(lp['p95_ms'])}")
    if r["rotas"]:
        print("Rotas: " + ", ".join(f"{k} {v}" for k, v in sorted(r["rotas"].items())))
    g = r["guardiao"]
    if g["conferidas"]:
        print(f"Guardião: {g['descartadas']} de {g['conferidas']} respostas de agente descartadas")
    if r["latencia_por_etapa"]:
        print("\nTempo por etapa (p50 / p95):")
        for k, v in r["latencia_por_etapa"].items():
            print(f"  {k:<22} {ms(v['p50_ms']):>8} / {ms(v['p95_ms'])}")
    if r["gemini"]:
        print("\nChamadas ao Gemini:")
        for k, c in r["gemini"].items():
            custo = "" if c["custo_usd"] is None else f" · US$ {c['custo_usd']:.4f}"
            print(f"  {k:<28} {c['chamadas']:>4} chamadas ({c['falhas']} falhas) · p50 {ms(c['p50_ms'])} · "
                  f"tokens {c['tokens_entrada']} + {c['tokens_saida']}{custo} · prompt {', '.join(c['prompt_versoes'])}")
    s = r["agente_sql"]
    if s:
        print(f"\nagente-sql (metricas.db): {s['operacoes']} operações, {s['sucesso']} com sucesso · "
              f"p50 {ms(s['p50_ms'])}, p95 {ms(s['p95_ms'])} · tokens {s['tokens_entrada']} + {s['tokens_saida']}")
    t = r["tokens_total"]
    print(f"\nTokens no total: {t['entrada']} de entrada + {t['saida']} de saída")
    if r["custo_total_usd"] is None:
        print("Custo: defina PRISMA_PRECO_ENTRADA_1M e PRISMA_PRECO_SAIDA_1M no .env (US$ por 1 milhão de tokens).")
    else:
        por = r["custo_por_pergunta_usd"]
        print(f"Custo estimado: US$ {r['custo_total_usd']:.4f}" + (f" · US$ {por:.5f} por pergunta" if por else ""))
