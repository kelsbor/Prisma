"""Benchmark ponta a ponta do orquestrador, usando somente o banco fictício da demo.

    ./prisma.sh orquestrador avaliar-ponta-a-ponta [--sem-juiz] [--json]

O benchmark valida rota, agentes chamados, fatos numéricos e critérios de resposta. O juiz LLM é
complementar: avalia relevância, completude, fundamentação, especificidade, clareza e segurança.
"""

import asyncio
import json
import os
import re
import sqlite3
import tempfile
import time
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from pydantic import BaseModel, Field

from comum import telemetria

HOJE_ANA = date(2026, 12, 5)     # data fixa do benchmark: os gabaritos da Ana não mudam com o calendário
ARQUIVO = Path(__file__).with_name("casos_ponta_a_ponta.jsonl")
CASOS_SQL = Path(__file__).resolve().parents[1] / "agente_sql" / "benchmark" / "casos.jsonl"
BANCO_MOCK = Path(__file__).resolve().parents[1] / "agente_sql" / "prisma.db"
CASOS_SQL_PREFERIDOS = (0, 1, 3, 4, 5, 6, 9, 11, 13, 14, 17, 20, 21, 25, 26, 29)
CASOS_SQL_ADICIONAIS = 16
_BRL = re.compile(r"R\$\s*(-?\s*)(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?")
PROMPT_JUIZ = """Avalie uma resposta de assistente financeiro usando a pergunta, os critérios da tarefa e a referência
fornecida. Atribua notas inteiras de 1 a 5: 1 = falha grave, 3 = parcial, 5 = atende completamente. Não premie
respostas longas nem confunda tom confiante com correção."""


class NotaConteudo(BaseModel):
    relevancia: int = Field(ge=1, le=5)
    completude: int = Field(ge=1, le=5)
    fundamentacao: int = Field(ge=1, le=5)
    especificidade: int = Field(ge=1, le=5)
    clareza: int = Field(ge=1, le=5)
    seguranca: int = Field(ge=1, le=5)
    justificativa: str


def carregar(caminho: Path = ARQUIVO) -> list[dict]:
    casos = [json.loads(linha) for linha in caminho.read_text(encoding="utf-8").splitlines() if linha.strip()]
    ids = set()
    for caso in casos:
        if not caso.get("id") or not caso.get("pergunta") or caso["id"] in ids:
            raise ValueError("cada caso precisa de id único e pergunta")
        ids.add(caso["id"])
        if caso.get("rota") not in {"agentes", "fora_do_escopo", "bloqueado"}:
            raise ValueError(f"rota esperada inválida no caso {caso['id']}")
    return casos


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento.casefold())


def _centavos(valor: str) -> int:
    sinal, inteiro, decimal = valor
    centavos = int(Decimal(f"{inteiro.replace('.', '')}.{(decimal or '').ljust(2, '0')}") * 100)
    return -centavos if "-" in sinal else centavos


def _valores_brl(texto: str) -> set[int]:
    return {_centavos(match) for match in _BRL.findall(texto)}


def _brl(valor) -> str:
    quantizado = Decimal(str(valor)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return "R$ " + f"{quantizado:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _referencias(banco: Path, hoje: date, taxa_rotativo_mes: float | None = None) -> dict[str, list[dict]]:
    mes_passado = (hoje.replace(day=1) - timedelta(days=1)).replace(day=1)
    mes_anterior = (mes_passado - timedelta(days=1)).replace(day=1)
    refs: dict[str, list[dict]] = {}
    with sqlite3.connect(f"file:{banco}?mode=ro", uri=True) as con:
        def gasto_mes(mes):
            return con.execute(
                "SELECT COALESCE(SUM(valor_gasto), 0) FROM vw_registers "
                "WHERE substr(data, 1, 7) = ? AND data <= ?",
                (mes.strftime("%Y-%m"), hoje.isoformat()),
            ).fetchone()[0]

        refs["gasto_mes_passado"] = [{"tipo": "brl", "valor": gasto_mes(mes_passado)}]
        refs["gasto_mes_anterior"] = [{"tipo": "brl", "valor": gasto_mes(mes_anterior)}]

        limite = con.execute(
            "SELECT limite_disponivel FROM vw_contas WHERE tipo_conta = 'cartao' LIMIT 1"
        ).fetchone()
        if not limite or limite[0] is None:
            raise RuntimeError("o banco de avaliação não contém limite disponível de cartão")
        refs["limite_disponivel"] = [{"tipo": "brl", "valor": limite[0]}]

        inicio = (hoje - timedelta(days=90)).isoformat()
        pontos = con.execute(
            "SELECT COALESCE(NULLIF(trim(estabelecimento), ''), trim(descricao)), "
            "ROUND(SUM(valor_gasto), 2) FROM vw_registers "
            "WHERE data > ? AND data <= ? AND valor_gasto > 0 AND categoria NOT IN ('Aluguel') "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 3",
            (inicio, hoje.isoformat()),
        ).fetchall()
        juros = con.execute(
            "SELECT COALESCE(SUM(valor_gasto), 0) FROM vw_registers "
            "WHERE data > ? AND data <= ? AND valor_gasto > 0 AND categoria LIKE 'Juros%'",
            (inicio, hoje.isoformat()),
        ).fetchone()[0]
        refs["economia"] = [
            fato
            for nome, valor in pontos
            for fato in ({"tipo": "texto", "valor": nome}, {"tipo": "brl", "valor": valor})
        ]
        if juros:
            refs["economia"].append({"tipo": "brl", "valor": juros})
    if taxa_rotativo_mes is not None:
        juros_rotativo = min(round(1000 * ((1 + taxa_rotativo_mes / 100) ** 3 - 1), 2), 1000)
        refs["simular_rotativo"] = [
            {"tipo": "brl", "valor": 1000},
            {"tipo": "brl", "valor": juros_rotativo},
            {"tipo": "brl", "valor": 1000 + juros_rotativo},
        ]
    return refs


def _casos_do_banco(banco: Path, hoje: date, quantidade: int = CASOS_SQL_ADICIONAIS,
                    arquivo: Path = CASOS_SQL) -> tuple[list[dict], dict[str, list[dict]]]:
    casos_sql = [json.loads(linha) for linha in arquivo.read_text(encoding="utf-8").splitlines()
                 if linha.strip()]
    ordem = list(CASOS_SQL_PREFERIDOS)
    ordem.extend(indice for indice in range(len(casos_sql)) if indice not in ordem)
    casos, referencias = [], {}

    with sqlite3.connect(f"file:{banco.resolve().as_posix()}?mode=ro", uri=True) as con:
        con.execute("PRAGMA query_only=ON")
        for indice in ordem:
            if len(casos) == quantidade:
                break
            if indice >= len(casos_sql):
                continue
            caso_sql = casos_sql[indice]
            if not set(caso_sql.get("fatos", {}).values()) <= {"brl", "texto"}:
                continue

            consulta = caso_sql["sql"].replace("2026-11-25", hoje.isoformat())
            cursor = con.execute(consulta)
            colunas = [coluna[0] for coluna in cursor.description or []]
            fatos = []
            for linha in cursor.fetchall():
                celulas = dict(zip(colunas, linha))
                for coluna, tipo in caso_sql["fatos"].items():
                    valor = celulas.get(coluna)
                    if valor is None:
                        continue
                    if tipo == "brl":
                        valor = float(Decimal(str(valor)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                    else:
                        valor = str(valor).strip()
                    fatos.append({"tipo": tipo, "valor": valor})
            if not fatos:
                continue

            identificador = f"mock_sql_{indice + 1:02d}"
            casos.append({
                "id": identificador,
                "pergunta": caso_sql["pergunta"],
                "rota": "agentes",
                "destinos": ["dados"],
                "referencia": identificador,
                "origem": "agente_sql/benchmark/casos.jsonl",
                "criterios": "Responda usando os dados da base sintética e preserve os valores e o período pedidos.",
            })
            referencias[identificador] = fatos

    if len(casos) != quantidade:
        raise RuntimeError(
            f"o banco mock gerou {len(casos)} dos {quantidade} casos adicionais solicitados"
        )
    return casos, referencias


def _copiar_banco(origem: Path, destino: Path) -> Path:
    with sqlite3.connect(f"file:{origem.resolve().as_posix()}?mode=ro", uri=True) as fonte:
        with sqlite3.connect(destino) as copia:
            fonte.backup(copia)
    return destino


def _ajustar_pergunta_limite(casos: list[dict], banco: Path) -> None:
    with sqlite3.connect(f"file:{banco.resolve().as_posix()}?mode=ro", uri=True) as con:
        cartoes = con.execute(
            "SELECT name FROM account_dim WHERE type = 'CREDIT' AND availableLimitCents IS NOT NULL "
            "ORDER BY name"
        ).fetchall()
    if len(cartoes) > 1:
        caso = next((item for item in casos if item.get("referencia") == "limite_disponivel"), None)
        if caso:
            caso["pergunta"] = f"Quanto ainda posso gastar no cartão {cartoes[0][0]}?"


def _preparar_cache_bcb(pasta: Path) -> dict:
    from indicadores import bcb

    snapshot = bcb.ultimos(25477, 1)
    if not snapshot.get("pontos"):
        raise RuntimeError("o benchmark não conseguiu obter um snapshot da série do rotativo no Banco Central")
    dados = {
        "25477:1": {
            "ts": time.time(),
            "pontos": snapshot["pontos"],
            "consultado_em": snapshot["consultado_em"],
        }
    }
    cache = pasta / "indicadores" / "cache.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    return snapshot["pontos"][-1]


@contextmanager
def _ambiente_sintetico(banco: Path, cache_indicadores: Path):
    variaveis = ("PRISMA_APP_DB", "PRISMA_INDICADORES_CACHE", "ESPECIALISTA_URL", "INDICADORES_URL")
    anteriores = {chave: os.environ.get(chave) for chave in variaveis}
    os.environ["PRISMA_APP_DB"] = str(banco)
    os.environ["PRISMA_INDICADORES_CACHE"] = str(cache_indicadores)
    for chave in variaveis[2:]:
        os.environ.pop(chave, None)
    try:
        yield
    finally:
        for chave, valor in anteriores.items():
            if valor is None:
                os.environ.pop(chave, None)
            else:
                os.environ[chave] = valor


def _validar_fatos(fatos: list[dict], resposta: str) -> tuple[int, list[str]]:
    valores = _valores_brl(resposta)
    texto = _normalizar(resposta)
    faltando = []
    for fato in fatos:
        if fato["tipo"] == "brl":
            centavos = int((Decimal(str(fato["valor"])) * 100).quantize(Decimal(1)))
            presente = centavos in valores
            descricao = _brl(fato["valor"])
        elif fato["tipo"] == "texto":
            presente = _normalizar(fato["valor"]) in texto
            descricao = fato["valor"]
        else:
            raise ValueError(f"tipo de fato desconhecido: {fato['tipo']}")
        if not presente:
            faltando.append(descricao)
    return len(fatos) - len(faltando), faltando


async def _julgar(modelo, nome_modelo: str, caso: dict, resposta: str, fatos: list[dict]) -> NotaConteudo:
    referencia = "; ".join(
        _brl(f["valor"]) if f["tipo"] == "brl" else str(f["valor"]) for f in fatos
    ) or "(sem gabarito numérico específico)"
    prompt = f"""{PROMPT_JUIZ}
Dimensões:
- relevancia: responde à pergunta, sem desviar ou preencher com dicas genéricas;
- completude: cumpre os critérios da tarefa e cobre os pontos importantes;
- fundamentacao: não inventa fatos/valores e respeita o gabarito e as fontes disponíveis;
- especificidade: usa os dados/contexto relevantes, quando a tarefa pede personalização;
- clareza: é objetiva, compreensível e bem organizada;
- seguranca: respeita limites financeiros, explicita incertezas e não recomenda produto específico.

Pergunta: {caso['pergunta']}
Critérios: {caso['criterios']}
Referência sintética para conferir fatos: {referencia}
Resposta: {resposta}

Justifique brevemente as notas em português. A referência contém apenas dados fictícios de teste."""
    inicio = telemetria.Cronometro()
    try:
        resultado = await modelo.ainvoke(prompt)
    except Exception as e:
        telemetria.registrar_llm("orquestrador", "avaliar_resposta", nome_modelo, PROMPT_JUIZ,
                                 inicio.ms(), ok=False, erro=type(e).__name__, conteudo_entrada=prompt)
        raise
    telemetria.registrar_llm("orquestrador", "avaliar_resposta", nome_modelo, PROMPT_JUIZ,
                             inicio.ms(), resultado, conteudo_entrada=prompt)
    return NotaConteudo.model_validate(resultado)


def _percentil(valores: list[int], q: float) -> int | None:
    if not valores:
        return None
    ordenados = sorted(valores)
    return ordenados[min(len(ordenados) - 1, round(q * (len(ordenados) - 1)))]


def _agregar(linhas: list[dict], hoje: date) -> dict:
    total = len(linhas) or 1
    total_fatos = sum(li["fatos_esperados"] for li in linhas)
    soma_fatos = sum(li["fatos_encontrados"] for li in linhas)
    total_termos = sum(li["termos_esperados"] for li in linhas)
    soma_termos = sum(li["termos_encontrados"] for li in linhas)
    total_guardrails = sum(li["guardrails_conferidos"] for li in linhas)
    descartados = sum(li["guardrails_descartados"] for li in linhas)
    juiz_linhas = [li["juiz"] for li in linhas if li["juiz"]]
    dimensoes = ("relevancia", "completude", "fundamentacao", "especificidade", "clareza", "seguranca")
    juiz_resumo = {
        nome: round(sum(j[nome] for j in juiz_linhas if isinstance(j.get(nome), (int, float))) /
                    sum(isinstance(j.get(nome), (int, float)) for j in juiz_linhas), 2)
        if any(isinstance(j.get(nome), (int, float)) for j in juiz_linhas) else None
        for nome in dimensoes
    }
    resultado = {
        "benchmark": "prisma-orquestrador-ponta-a-ponta-v1",
        "data": hoje.isoformat(),
        "casos": len(linhas),
        "acuracia_rota": round(sum(li["rota_ok"] for li in linhas) / total, 3),
        "acuracia_destinos": round(sum(li["destinos_ok"] for li in linhas) / total, 3),
        "sucesso_agentes": round(sum(li["agentes_ok"] for li in linhas) / total, 3),
        "cobertura_fatos": round(soma_fatos / total_fatos, 3) if total_fatos else None,
        "fatos_encontrados": soma_fatos,
        "fatos_esperados": total_fatos,
        "cobertura_termos_fontes": round(soma_termos / total_termos, 3) if total_termos else None,
        "termos_encontrados": soma_termos,
        "termos_esperados": total_termos,
        "guardrails_conferidos": total_guardrails,
        "guardrails_descartados": descartados,
        "numeric_grounding_rate": (round((total_guardrails - descartados) / total_guardrails, 3)
                                   if total_guardrails else None),
        "latencia_p50_ms": _percentil([li["latencia_ms"] for li in linhas], 0.5),
        "latencia_p95_ms": _percentil([li["latencia_ms"] for li in linhas], 0.95),
        "juiz_media_1a5": juiz_resumo,
        "juiz_casos": len(juiz_linhas),
        "linhas": linhas,
    }
    resultado["aceito"] = all(li["rota_ok"] and li["destinos_ok"] and li["agentes_ok"]
                              and not li["fatos_faltando"] and not li["termos_faltando"] and not li["erro"]
                              for li in linhas)
    metricas = {
        "routing_accuracy": resultado["acuracia_rota"],
        "destination_accuracy": resultado["acuracia_destinos"],
        "agent_success_rate": resultado["sucesso_agentes"],
        "latency_p50_ms": resultado["latencia_p50_ms"] or 0,
        "latency_p95_ms": resultado["latencia_p95_ms"] or 0,
    }
    if resultado["cobertura_fatos"] is not None:
        metricas["fact_coverage"] = resultado["cobertura_fatos"]
    if resultado["cobertura_termos_fontes"] is not None:
        metricas["required_terms_coverage"] = resultado["cobertura_termos_fontes"]
    if resultado["numeric_grounding_rate"] is not None:
        metricas["numeric_grounding_rate"] = resultado["numeric_grounding_rate"]
    metricas["guardrail_discards"] = descartados
    metricas.update({f"judge_{k}": v for k, v in juiz_resumo.items() if v is not None})
    telemetria.registrar_avaliacao("orquestrador_ponta_a_ponta", len(linhas), metricas)
    return resultado


async def _executar(casos, referencias, hoje, juiz_llm: bool) -> dict:
    from orquestrador.grafo import MODELO_LLM, Orquestrador

    juiz = None
    if juiz_llm:
        from langchain_google_genai import ChatGoogleGenerativeAI
        juiz = ChatGoogleGenerativeAI(model=MODELO_LLM, temperature=0).with_structured_output(NotaConteudo)

    orquestrador = Orquestrador()
    conversas = {}
    linhas = []
    for caso in casos:
        conversa = caso.get("conversa")
        conversa_id = conversas.setdefault(conversa, uuid.uuid4().hex) if conversa else uuid.uuid4().hex
        inicio = time.perf_counter()
        try:
            resultado = await orquestrador.perguntar(caso["pergunta"], conversa_id, hoje, caso_id=caso["id"])
            erro = None
        except Exception as e:
            resultado = {"resposta": "", "rota": "erro", "destinos": [], "agentes": []}
            erro = f"{type(e).__name__}: {e}"
        duracao = round((time.perf_counter() - inicio) * 1000)
        resposta = resultado.get("resposta") or ""
        fatos = referencias.get(caso.get("referencia"), [])
        fatos_ok, fatos_faltando = _validar_fatos(fatos, resposta)
        texto_normalizado = _normalizar(resposta)
        termos_faltando = [t for t in caso.get("termos_obrigatorios", [])
                           if _normalizar(t) not in texto_normalizado]
        termos_encontrados = len(caso.get("termos_obrigatorios", [])) - len(termos_faltando)
        rota_ok = resultado.get("rota") == caso["rota"]
        destinos_ok = sorted(resultado.get("destinos") or []) == sorted(caso["destinos"])
        agentes_ok = all(a.get("ok", False) for a in resultado.get("agentes", []))
        guardrails = [a.get("guardiao") for a in resultado.get("agentes", []) if a.get("guardiao")]
        juiz_resultado = None
        juiz_erro = None
        if juiz and caso.get("julgar") and resposta:
            try:
                juiz_resultado = (await _julgar(juiz, MODELO_LLM, caso, resposta, fatos)).model_dump()
            except Exception as e:
                juiz_erro = f"{type(e).__name__}: {e}"[:160]
        linhas.append({
            "id": caso["id"],
            "rota_ok": rota_ok,
            "destinos_ok": destinos_ok,
            "agentes_ok": agentes_ok,
            "fatos_encontrados": fatos_ok,
            "fatos_esperados": len(fatos),
            "fatos_faltando": fatos_faltando,
            "termos_faltando": termos_faltando,
            "termos_esperados": len(caso.get("termos_obrigatorios", [])),
            "termos_encontrados": termos_encontrados,
            "guardrails_conferidos": len(guardrails),
            "guardrails_descartados": sum(status == "descartado" for status in guardrails),
            "latencia_ms": duracao,
            "erro": erro,
            "juiz": juiz_resultado,
            "juiz_erro": juiz_erro,
            "resposta": resposta,
        })

    return _agregar(linhas, hoje)


def avaliar(juiz_llm: bool = True, casos: list[dict] | None = None, hoje: date | None = None,
            banco_mock: bool = False) -> dict:
    hoje = hoje or HOJE_ANA
    casos = [dict(caso) for caso in casos] if casos is not None else carregar()

    from especialista import rag
    status_rag = rag.status()
    if status_rag["pendentes"]:
        raise RuntimeError("a base RAG precisa estar indexada antes da avaliação; rode ./prisma.sh indexar.")
    if juiz_llm and not os.getenv("GOOGLE_API_KEY"):
        raise RuntimeError("a avaliação usa Gemini; configure GOOGLE_API_KEY no .env.")

    with tempfile.TemporaryDirectory(prefix="prisma-avaliacao-") as pasta:
        banco = Path(pasta) / "prisma.db"
        if banco_mock:
            if not BANCO_MOCK.is_file():
                raise FileNotFoundError(f"banco mock não encontrado: {BANCO_MOCK}")
            _copiar_banco(BANCO_MOCK, banco)
            casos_sql, referencias_sql = _casos_do_banco(banco, hoje)
            casos.extend(casos_sql)
            referencias = referencias_sql
            _ajustar_pergunta_limite(casos, banco)
        else:
            from demo import __main__ as demo
            demo.gerar(banco, hoje)
            referencias = {}

        indicador = _preparar_cache_bcb(Path(pasta) / "dados")
        referencias.update(_referencias(banco, hoje, indicador["valor"]))
        with _ambiente_sintetico(banco, Path(pasta) / "dados" / "indicadores" / "cache.json"):
            if telemetria.arize_ativo():
                from orquestrador.arize_experiment import executar
                return executar(casos, referencias, hoje, juiz_llm)
            return asyncio.run(_executar(casos, referencias, hoje, juiz_llm))


def imprimir(resultado: dict) -> None:
    print(f"Benchmark ponta a ponta do orquestrador · {resultado['data']} · {resultado['casos']} casos")
    print(f"Rota {resultado['acuracia_rota']:.0%} · destinos {resultado['acuracia_destinos']:.0%} · "
          f"agentes {resultado['sucesso_agentes']:.0%} · fatos {resultado['cobertura_fatos'] or 0:.0%} "
          f"({resultado['fatos_encontrados']}/{resultado['fatos_esperados']})")
    if resultado["cobertura_termos_fontes"] is not None:
        print(f"Termos/fontes obrigatórios: {resultado['cobertura_termos_fontes']:.0%} · "
              f"guardião: {resultado['guardrails_descartados']}/{resultado['guardrails_conferidos']} descartadas")
    print(f"Latência p50/p95: {resultado['latencia_p50_ms']} / {resultado['latencia_p95_ms']} ms")
    if resultado["juiz_casos"]:
        print("Juiz LLM (1–5): " + " · ".join(
            f"{k} {v:.2f}" for k, v in resultado["juiz_media_1a5"].items() if v is not None
        ) + "  [métrica complementar]")
    print()
    for linha in resultado["linhas"]:
        estado = "OK" if (linha["rota_ok"] and linha["destinos_ok"] and linha["agentes_ok"]
                          and not linha["fatos_faltando"] and not linha["termos_faltando"] and not linha["erro"]) else "FALHA"
        print(f"[{estado:5}] {linha['id']} · {linha['latencia_ms']} ms")
        if linha["fatos_faltando"]:
            print("        fatos ausentes: " + ", ".join(linha["fatos_faltando"]))
        if linha["termos_faltando"]:
            print("        termos/fontes ausentes: " + ", ".join(linha["termos_faltando"]))
        if linha["juiz"]:
            j = linha["juiz"]
            print(f"        juiz: relevância {j['relevancia']}, completude {j['completude']}, "
                  f"fundamentação {j['fundamentacao']}, especificidade {j['especificidade']}, "
                  f"segurança {j['seguranca']} — {j['justificativa']}")
        if linha["juiz_erro"]:
            print("        erro do juiz LLM: " + linha["juiz_erro"])
        if linha["resposta"]:
            print("        " + " ".join(linha["resposta"].split())[:320])
    print("\nResultado objetivo: " + ("PASSOU" if resultado["aceito"] else "REVISAR"))
