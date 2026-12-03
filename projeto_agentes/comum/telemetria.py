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
import re
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from comum.config import DATA_DIR, RAIZ, log

_LABEL = re.compile(r"[a-zA-Z0-9_.-]{1,64}\Z")
_OPENINFERENCE_KINDS = {"AGENT", "CHAIN", "LLM", "RETRIEVER", "TOOL"}
_PHOENIX_PROVIDER = None
_PHOENIX_TENTADO = False
_PHOENIX_AVISOS: set[str] = set()


def arquivo() -> Path:
    return DATA_DIR / "logs" / "telemetria.jsonl"


def ativa() -> bool:
    return (os.getenv("PRISMA_TELEMETRIA") or "1") != "0"


def phoenix_ativo() -> bool:
    return (os.getenv("PRISMA_PHOENIX") or "").lower() in {"1", "true", "yes", "on"}


def phoenix_conteudo_ativo() -> bool:
    return phoenix_ativo() and (os.getenv("PRISMA_PHOENIX_CONTEUDO") or "") == "1"


def phoenix_base_url() -> str:
    endpoint = os.getenv("PRISMA_PHOENIX_ENDPOINT") or "http://127.0.0.1:6006/v1/traces"
    parsed = urlsplit(endpoint)
    if (parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("o endpoint OTLP precisa apontar para loopback")
    return f"{parsed.scheme}://{parsed.netloc}"


def iniciar_phoenix() -> bool:
    """Configura o exporter apenas para um Phoenix local; tracing pode conter prompts e respostas."""
    global _PHOENIX_PROVIDER, _PHOENIX_TENTADO
    if not phoenix_ativo():
        return False
    if _PHOENIX_TENTADO:
        return _PHOENIX_PROVIDER is not None
    _PHOENIX_TENTADO = True
    endpoint = os.getenv("PRISMA_PHOENIX_ENDPOINT") or "http://127.0.0.1:6006/v1/traces"
    try:
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("o endpoint OTLP precisa apontar para loopback")
        if parsed.path in {"", "/"}:
            endpoint = endpoint.rstrip("/") + "/v1/traces"
        elif parsed.path.rstrip("/") != "/v1/traces":
            raise ValueError("o caminho do endpoint Phoenix deve ser /v1/traces")
        projeto = os.getenv("PRISMA_PHOENIX_PROJETO") or "prisma"
        os.environ["PHOENIX_COLLECTOR_ENDPOINT"] = endpoint
        os.environ["PHOENIX_PROJECT_NAME"] = projeto
        from phoenix.otel import register
        _PHOENIX_PROVIDER = register(endpoint=endpoint, protocol="http/protobuf", project_name=projeto,
                                     batch=True, auto_instrument=False, verbose=False)
        if phoenix_conteudo_ativo():
            try:
                from openinference.instrumentation.langchain import LangChainInstrumentor
                LangChainInstrumentor().instrument(tracer_provider=_PHOENIX_PROVIDER)
            except Exception as e:
                _avisar_phoenix("langchain", f"Falha ao instrumentar LangChain ({type(e).__name__}); "
                                             "os spans do Prisma continuarão ativos.")
    except Exception as e:
        _avisar_phoenix("inicializacao", f"Phoenix local indisponível ({type(e).__name__}); "
                                           "o agente continuará sem tracing.")
    return _PHOENIX_PROVIDER is not None


def _avisar_phoenix(chave: str, mensagem: str) -> None:
    if chave not in _PHOENIX_AVISOS:
        _PHOENIX_AVISOS.add(chave)
        log("telemetria", mensagem)


def _adicionar_atributos(span_atual, atributos: dict | None) -> None:
    if not atributos:
        return
    for chave, valor in atributos.items():
        if not isinstance(chave, str) or not _LABEL.fullmatch(chave):
            continue
        if isinstance(valor, (str, bool, int, float)):
            if isinstance(valor, str) and not _LABEL.fullmatch(valor):
                continue
            span_atual.set_attribute(chave, valor)
        elif isinstance(valor, (list, tuple)) and all(isinstance(v, str) and _LABEL.fullmatch(v) for v in valor):
            span_atual.set_attribute(chave, list(valor))


@contextmanager
def span(nome: str, atributos: dict | None = None, tipo: str | None = None):
    """Cria um span de negócio sem serializar argumentos/respostas automaticamente."""
    if not phoenix_ativo() or not iniciar_phoenix():
        yield None
        return
    try:
        if not isinstance(nome, str) or not _LABEL.fullmatch(nome):
            raise ValueError("nome de span inválido")
        if tipo is not None and tipo not in _OPENINFERENCE_KINDS:
            raise ValueError("tipo OpenInference inválido")
        tracer = _PHOENIX_PROVIDER.get_tracer("prisma")
    except Exception as e:
        _avisar_phoenix("tracer", f"Falha ao criar tracer Phoenix ({type(e).__name__}); "
                                  "o agente continuará sem tracing.")
        yield None
        return
    try:
        contexto = tracer.start_as_current_span(nome)
        span_atual = contexto.__enter__()
    except Exception as e:
        _avisar_phoenix("span", f"Falha ao iniciar span Phoenix ({type(e).__name__}); "
                                "o agente continuará sem tracing.")
        yield None
        return
    try:
        _adicionar_atributos(span_atual, atributos)
        if tipo:
            span_atual.set_attribute("openinference.span.kind", tipo)
    except Exception as e:
        _avisar_phoenix("atributos", f"Falha ao registrar atributos Phoenix ({type(e).__name__}); "
                                     "o span continuará sem atributos.")
    try:
        yield span_atual
    except BaseException:
        try:
            contexto.__exit__(*sys.exc_info())
        except Exception as e:
            _avisar_phoenix("detach", f"Falha ao encerrar span Phoenix ({type(e).__name__}); "
                                      "a resposta continuará sem interrupção.")
        raise
    else:
        try:
            contexto.__exit__(None, None, None)
        except Exception as e:
            _avisar_phoenix("detach", f"Falha ao encerrar span Phoenix ({type(e).__name__}); "
                                      "a resposta continuará sem interrupção.")


def _serializar_conteudo(valor) -> str | None:
    if valor is None:
        return None
    if hasattr(valor, "model_dump"):
        valor = valor.model_dump()
    if hasattr(valor, "content"):
        valor = valor.content
    return valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False, default=str)


def _definir_conteudo(span_atual, chave: str, valor) -> None:
    if span_atual is None or not phoenix_conteudo_ativo():
        return
    try:
        conteudo = _serializar_conteudo(valor)
        if conteudo is not None:
            span_atual.set_attribute(chave, conteudo)
    except Exception as e:
        _avisar_phoenix("conteudo", f"Falha ao registrar conteúdo de teste Phoenix ({type(e).__name__}).")


def definir_input(span_atual, valor) -> None:
    """Registra input de um span somente no modo explicitamente habilitado para testes sintéticos."""
    _definir_conteudo(span_atual, "input.value", valor)


def definir_output(span_atual, valor) -> None:
    """Registra output de um span somente no modo explicitamente habilitado para testes sintéticos."""
    _definir_conteudo(span_atual, "output.value", valor)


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


def registrar_avaliacao(benchmark: str, casos: int, metricas: dict[str, int | float | None]) -> None:
    """Registra scores agregados no Phoenix local, sem exemplos individuais."""
    if not phoenix_ativo():
        return
    atributos = {"prisma.eval.benchmark": benchmark, "prisma.eval.cases": casos}
    for nome, valor in metricas.items():
        if isinstance(nome, str) and _LABEL.fullmatch(nome) and isinstance(valor, (int, float)) and \
                not isinstance(valor, bool):
            atributos[f"prisma.eval.{nome}"] = valor
    with span("prisma.evaluation", atributos, tipo="CHAIN"):
        pass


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
                  ok: bool = True, erro: str | None = None, conteudo_entrada=None) -> None:
    entrada, saida = tokens(mensagem) if mensagem is not None else (None, None)
    registrar({"tipo": "llm", "componente": componente, "etapa": etapa, "modelo": modelo,
               "prompt_versao": versao_prompt(prompt), "ms": ms, "tokens_entrada": entrada,
               "tokens_saida": saida, "ok": ok, **({"erro": erro[:120]} if erro else {})})
    atributos = {
        "prisma.llm.component": componente,
        "prisma.llm.stage": etapa,
        "prisma.llm.model": modelo,
        "prisma.llm.prompt_version": versao_prompt(prompt),
        "prisma.llm.duration_ms": ms,
        "prisma.llm.success": ok,
    }
    if entrada is not None:
        atributos["prisma.llm.input_tokens"] = entrada
    if saida is not None:
        atributos["prisma.llm.output_tokens"] = saida
    if entrada is not None and saida is not None:
        custo = _custo(entrada, saida)
        if custo is not None:
            atributos["prisma.llm.estimated_cost_usd"] = custo
    with span("prisma.llm.call", atributos, tipo="LLM") as trace:
        definir_input(trace, conteudo_entrada if conteudo_entrada is not None else prompt)
        definir_output(trace, mensagem if mensagem is not None else ({"error": erro} if erro else None))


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
