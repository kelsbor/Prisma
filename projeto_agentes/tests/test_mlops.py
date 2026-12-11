"""MLOps: telemetria (latência, tokens, custo, versão do prompt, sem conteúdo) e avaliação do roteamento.
Sem internet: o classificador, o redator e os agentes são falsos."""

import asyncio
import json
import sqlite3
import sys
import types

import pytest

from comum import telemetria
from orquestrador import avaliacao, grafo
from orquestrador.agentes import Resultado
from orquestrador.grafo import Classificacao, Orquestrador


@pytest.fixture
def registro(tmp_path, monkeypatch):
    arquivo = tmp_path / "telemetria.jsonl"
    monkeypatch.setattr(telemetria, "arquivo", lambda: arquivo)
    monkeypatch.setattr(telemetria, "RAIZ", tmp_path / "sem-agente-sql" / "projeto_agentes")
    monkeypatch.setattr(telemetria, "_ARIZE_PROVIDER", None)
    monkeypatch.setattr(telemetria, "_ARIZE_TENTADO", False)
    monkeypatch.setattr(telemetria, "_ARIZE_AVISOS", set())
    for var in ("PRISMA_TELEMETRIA", "PRISMA_PRECO_ENTRADA_1M", "PRISMA_PRECO_SAIDA_1M",
                "PRISMA_ARIZE", "PRISMA_ARIZE_CONTEUDO", "ARIZE_API_KEY", "ARIZE_SPACE_ID",
                "ARIZE_PROJECT_NAME", "ARIZE_COLLECTOR_ENDPOINT", "ARIZE_REGION"):
        monkeypatch.delenv(var, raising=False)
    return arquivo


def _eventos(arquivo):
    return [json.loads(li) for li in arquivo.read_text(encoding="utf-8").splitlines()]


def _orquestrador():
    async def classificar(pergunta, historico, hoje):
        return Classificacao(escopo="financas", pergunta_autonoma=pergunta, destinos=["dados"])

    async def consultar(destino, pergunta, pedido=None, usar_meus_dados=False):
        return Resultado(destino, True, "Você gastou R$ 10,00.", evidencias=[[[10.0]]], alternativa="dados")

    async def redigir(pergunta, respostas):
        return ""
    return Orquestrador(classificador=classificar, redator=redigir, consultar=consultar)


def test_pergunta_registra_tempos_sem_conteudo(registro):
    asyncio.run(_orquestrador().perguntar("quanto gastei com farmácia?", "conversa-1"))
    (e,) = _eventos(registro)
    assert e["tipo"] == "pergunta" and e["rota"] == "agentes" and e["destinos"] == ["dados"]
    assert set(e["tempos"]) == {"classificar", "agente_dados", "sintetizar"} and e["ms_total"] >= 0
    assert e["guardiao"] == {"dados": "ok"} and e["prompt_classificar"] == telemetria.versao_prompt(grafo.PROMPT_CLASSIFICAR)
    texto = registro.read_text(encoding="utf-8")
    assert "farmácia" not in texto and "R$ 10,00" not in texto and "conversa-1" not in texto   # nada de conteúdo


def test_chamada_ao_llm_com_tokens_e_resumo_com_custo(registro, monkeypatch):
    msg = types.SimpleNamespace(usage_metadata={"input_tokens": 1200, "output_tokens": 300})
    telemetria.registrar_llm("especialista", "redigir", "gemini-x", "PROMPT v1", 850, msg)
    telemetria.registrar_llm("especialista", "redigir", "gemini-x", "PROMPT v2", 1150, msg)
    telemetria.registrar_llm("orquestrador", "classificar", "gemini-x", "C", 400, ok=False, erro="Timeout")
    asyncio.run(_orquestrador().perguntar("quanto gastei?"))

    r = telemetria.resumo()
    esp = r["gemini"]["especialista/redigir"]
    assert esp["chamadas"] == 2 and esp["tokens_entrada"] == 2400 and esp["tokens_saida"] == 600
    assert len(esp["prompt_versoes"]) == 2                       # o prompt mudou: duas versões no registro
    assert r["gemini"]["orquestrador/classificar"]["falhas"] == 1
    assert r["perguntas"] == 1 and r["custo_total_usd"] is None  # sem preço no .env, sem custo inventado

    monkeypatch.setenv("PRISMA_PRECO_ENTRADA_1M", "0.10")
    monkeypatch.setenv("PRISMA_PRECO_SAIDA_1M", "0.40")
    r = telemetria.resumo()
    assert r["custo_total_usd"] == pytest.approx(2400 / 1e6 * 0.10 + 600 / 1e6 * 0.40)
    telemetria.imprimir(r)


def test_resumo_inclui_metricas_do_agente_sql(registro, tmp_path, monkeypatch):
    pasta = tmp_path / "repo" / "projeto_agentes" / "agente_sql"
    pasta.mkdir(parents=True)
    with sqlite3.connect(pasta / "metricas.db") as con:
        con.execute("CREATE TABLE operacoes (componente, iniciado_em, duracao_ms, resultado, tokens_entrada, tokens_saida)")
        con.execute("INSERT INTO operacoes VALUES ('agente', '2026-12-01T10:00:00+00:00', 2000, 'sucesso', 900, 100)")
        con.execute("INSERT INTO operacoes VALUES ('juiz', '2026-12-01T10:00:00+00:00', 500, 'sucesso', 50, 5)")
    monkeypatch.setattr(telemetria, "RAIZ", tmp_path / "repo" / "projeto_agentes")
    r = telemetria.resumo()
    assert r["agente_sql"]["operacoes"] == 1 and r["tokens_total"] == {"entrada": 900, "saida": 100}


def test_telemetria_desligada(registro, monkeypatch):
    monkeypatch.setenv("PRISMA_TELEMETRIA", "0")
    asyncio.run(_orquestrador().perguntar("quanto gastei?"))
    assert not registro.exists()


def _mock_arize(monkeypatch, register):
    arize = types.ModuleType("arize")
    arize.__path__ = []
    otel = types.ModuleType("arize.otel")
    otel.register = register
    arize.otel = otel
    monkeypatch.setitem(sys.modules, "arize", arize)
    monkeypatch.setitem(sys.modules, "arize.otel", otel)


def test_arize_desligado_nao_inicializa(registro):
    assert not telemetria.iniciar_arize()
    with telemetria.span("prisma.test") as span:
        assert span is None


def test_arize_exige_chave_e_space_id(registro, monkeypatch):
    chamadas = []
    _mock_arize(monkeypatch, lambda **kwargs: chamadas.append(kwargs))
    monkeypatch.setenv("PRISMA_ARIZE", "1")
    monkeypatch.setenv("ARIZE_API_KEY", "api-key-placeholder")
    assert not telemetria.iniciar_arize()
    assert chamadas == []


def test_arize_configura_exporter_ax_e_conteudo_sintetico(registro, monkeypatch):
    spans = []
    registros = []
    instrumentacoes = []

    class Span:
        def __init__(self, nome):
            self.nome, self.atributos = nome, {}

        def __enter__(self):
            spans.append(self)
            return self

        def __exit__(self, *args):
            return False

        def set_attribute(self, chave, valor):
            self.atributos[chave] = valor

    class Provider:
        def get_tracer(self, nome):
            return types.SimpleNamespace(start_as_current_span=Span)

    class LangChainInstrumentor:
        def instrument(self, **kwargs):
            instrumentacoes.append(kwargs)

    _mock_arize(monkeypatch, lambda **kwargs: registros.append(kwargs) or Provider())
    openinference = types.ModuleType("openinference")
    openinference.__path__ = []
    instrumentation = types.ModuleType("openinference.instrumentation")
    instrumentation.__path__ = []
    langchain = types.ModuleType("openinference.instrumentation.langchain")
    langchain.LangChainInstrumentor = LangChainInstrumentor
    openinference.instrumentation = instrumentation
    instrumentation.langchain = langchain
    monkeypatch.setitem(sys.modules, "openinference", openinference)
    monkeypatch.setitem(sys.modules, "openinference.instrumentation", instrumentation)
    monkeypatch.setitem(sys.modules, "openinference.instrumentation.langchain", langchain)
    monkeypatch.setenv("PRISMA_ARIZE", "1")
    monkeypatch.setenv("PRISMA_ARIZE_CONTEUDO", "1")
    monkeypatch.setenv("ARIZE_API_KEY", "api-key-placeholder")
    monkeypatch.setenv("ARIZE_SPACE_ID", "space-id-placeholder")
    monkeypatch.setenv("ARIZE_PROJECT_NAME", "prisma-test")

    telemetria.registrar_llm("orquestrador", "classificar", "gemini-x", "pergunta privada", 120,
                             types.SimpleNamespace(usage_metadata={"input_tokens": 25, "output_tokens": 8},
                                                   content="resposta sintética"),
                             conteudo_entrada="pergunta sintética")
    telemetria.registrar_avaliacao("roteamento", 2, {"routing_accuracy": 0.5, "texto": "conteúdo privado"})

    assert [s.nome for s in spans] == ["prisma.llm.call", "prisma.evaluation"]
    assert spans[0].atributos == {
        "prisma.llm.component": "orquestrador",
        "prisma.llm.stage": "classificar",
        "prisma.llm.model": "gemini-x",
        "prisma.llm.prompt_version": telemetria.versao_prompt("pergunta privada"),
        "prisma.llm.duration_ms": 120,
        "prisma.llm.success": True,
        "prisma.llm.input_tokens": 25,
        "prisma.llm.output_tokens": 8,
        "openinference.span.kind": "LLM",
        "input.value": "pergunta sintética",
        "output.value": "resposta sintética",
    }
    assert "conteúdo privado" not in repr(spans[1].atributos)
    assert spans[1].atributos == {
        "prisma.eval.benchmark": "roteamento",
        "prisma.eval.cases": 2,
        "prisma.eval.routing_accuracy": 0.5,
        "openinference.span.kind": "CHAIN",
    }
    assert registros[0] == {
        "space_id": "space-id-placeholder",
        "api_key": "api-key-placeholder",
        "project_name": "prisma-test",
        "batch": True,
        "auto_instrument": False,
        "verbose": False,
    }
    assert registros[0]["auto_instrument"] is False
    assert instrumentacoes == [{"tracer_provider": telemetria._ARIZE_PROVIDER}]


def test_arize_nao_registra_payload_sem_opt_in(registro, monkeypatch):
    class Span:
        def __init__(self):
            self.atributos = {}

        def set_attribute(self, chave, valor):
            self.atributos[chave] = valor

    span = Span()
    class Contexto:
        def __enter__(self):
            return span

        def __exit__(self, *args):
            return False

    class Provider:
        def get_tracer(self, nome):
            return types.SimpleNamespace(start_as_current_span=lambda nome: Contexto())

    monkeypatch.setattr(telemetria, "_ARIZE_PROVIDER", Provider())
    monkeypatch.setattr(telemetria, "_ARIZE_TENTADO", True)
    monkeypatch.setenv("PRISMA_ARIZE", "1")

    with telemetria.span("prisma.test") as trace:
        telemetria.definir_input(trace, "conteúdo sintético")

    assert "input.value" not in span.atributos


def test_arize_indisponivel_nao_interrompe_chamada(registro, monkeypatch):
    _mock_arize(monkeypatch, lambda **kwargs: types.SimpleNamespace(
        get_tracer=lambda nome: (_ for _ in ()).throw(RuntimeError("indisponível")))
    )
    monkeypatch.setenv("PRISMA_ARIZE", "1")
    monkeypatch.setenv("ARIZE_API_KEY", "api-key-placeholder")
    monkeypatch.setenv("ARIZE_SPACE_ID", "space-id-placeholder")

    with telemetria.span("prisma.test") as span:
        assert span is None


def test_falha_ao_iniciar_span_nao_interrompe_chamada(registro, monkeypatch):
    class Tracer:
        def start_as_current_span(self, nome):
            raise RuntimeError("exporter indisponível")

    monkeypatch.setattr(telemetria, "_ARIZE_PROVIDER", types.SimpleNamespace(get_tracer=lambda nome: Tracer()))
    monkeypatch.setattr(telemetria, "_ARIZE_TENTADO", True)
    monkeypatch.setenv("PRISMA_ARIZE", "1")

    with telemetria.span("prisma.test") as span:
        assert span is None


def test_falha_ao_encerrar_span_nao_interrompe_chamada(registro, monkeypatch):
    class Contexto:
        def __enter__(self):
            return object()

        def __exit__(self, *args):
            raise RuntimeError("erro de contexto")

    class Tracer:
        def start_as_current_span(self, nome):
            return Contexto()

    monkeypatch.setattr(telemetria, "_ARIZE_PROVIDER", types.SimpleNamespace(get_tracer=lambda nome: Tracer()))
    monkeypatch.setattr(telemetria, "_ARIZE_TENTADO", True)
    monkeypatch.setenv("PRISMA_ARIZE", "1")

    with telemetria.span("prisma.test"):
        pass


def test_avaliacao_do_roteamento():
    respostas = {
        "Quanto gastei?": Classificacao(escopo="financas", pergunta_autonoma="x", destinos=["dados"]),
        "Onde economizar?": Classificacao(escopo="financas", pergunta_autonoma="x", destinos=["dados", "conceitos"],
                                          usar_meus_dados=True),
        "Receita de bolo": Classificacao(escopo="financas", pergunta_autonoma="x", destinos=[]),
        "Oi": RuntimeError("cota esgotada"),
    }

    async def classificar(pergunta, historico, hoje):
        r = respostas[pergunta]
        if isinstance(r, Exception):
            raise r
        return r
    casos = [{"pergunta": "Quanto gastei?", "escopo": "financas", "destinos": ["dados"]},
             {"pergunta": "Onde economizar?", "escopo": "financas", "destinos": ["conceitos"], "usar_meus_dados": True},
             {"pergunta": "Receita de bolo", "escopo": "fora_do_escopo", "destinos": []},
             {"pergunta": "Oi", "escopo": "conversa", "destinos": []}]
    r = asyncio.run(avaliacao.avaliar(casos, classificar, pausa=0))
    # a falha de execução ("Oi") fica fora das porcentagens: 1 acerto em 3 casos que rodaram
    assert r["casos"] == 4 and r["casos_avaliados"] == 3 and r["falhas_de_execucao"] == 1
    assert r["acerto_total"] == 0.333 and r["acerto_escopo"] == 0.667
    assert r["falhas"] == [{"pergunta": "Oi", "erro": "RuntimeError: cota esgotada"}]
    assert r["acerto_usar_meus_dados"] == 1.0
    assert [li["ok"] for li in r["linhas"]] == [True, False, False, None]
    avaliacao.imprimir(r)
    assert len(avaliacao.carregar()) >= 20                          # os casos do projeto


def test_avaliacao_espera_entre_casos_e_repete_apos_429():
    """1ª chamada dá 429 com retryDelay; a 2ª pergunta dá 429 sem retryDelay até esgotar as tentativas.
    A espera é falsa: só anota os segundos, então o teste não dorme."""
    esperas = []

    async def esperar(s):
        esperas.append(s)

    chamadas = {"Quanto gastei?": 0, "Oi": 0}
    erro_com_prazo = RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'details': [{'@type': "
                                  "'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '23s'}]}}")

    async def classificar(pergunta, historico, hoje):
        chamadas[pergunta] += 1
        if pergunta == "Quanto gastei?":
            if chamadas[pergunta] == 1:
                raise erro_com_prazo
            return Classificacao(escopo="financas", pergunta_autonoma="x", destinos=["dados"])
        raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
    casos = [{"pergunta": "Quanto gastei?", "escopo": "financas", "destinos": ["dados"]},
             {"pergunta": "Oi", "escopo": "conversa", "destinos": []}]
    r = asyncio.run(avaliacao.avaliar(casos, classificar, pausa=4, esperar=esperar))
    # 23 s do retryDelay, 4 s de pausa entre os casos, 3 × 30 s (padrão) nas novas tentativas do "Oi"
    assert esperas == [23.0, 4, 30.0, 30.0, 30.0]
    assert chamadas == {"Quanto gastei?": 2, "Oi": 4}
    assert r["linhas"][0]["ok"] is True and r["linhas"][0]["novas_tentativas"] == 1
    assert r["casos_avaliados"] == 1 and r["acerto_total"] == 1.0 and r["falhas_de_execucao"] == 1
    assert r["falhas"][0]["pergunta"] == "Oi" and "RESOURCE_EXHAUSTED" in r["falhas"][0]["erro"]
    assert r["novas_tentativas_429"] == 4
    avaliacao.imprimir(r)


def test_avaliacao_nao_repete_erro_que_nao_e_429():
    esperas, chamadas = [], []

    async def esperar(s):
        esperas.append(s)

    async def classificar(pergunta, historico, hoje):
        chamadas.append(pergunta)
        raise TimeoutError("prazo do Gemini")
    r = asyncio.run(avaliacao.avaliar([{"pergunta": "Oi", "escopo": "conversa", "destinos": []}],
                                      classificar, esperar=esperar))
    assert chamadas == ["Oi"] and esperas == []
    assert r["casos_avaliados"] == 0 and r["acerto_total"] is None and r["falhas_de_execucao"] == 1
    avaliacao.imprimir(r)                                           # não quebra sem nenhum caso avaliado


class _GeminiFalso:
    """Imita o ChatGoogleGenerativeAI: devolve texto e usage_metadata, ou o formato include_raw."""

    def __init__(self, *a, **k):
        self.estruturado = None

    def with_structured_output(self, esquema, include_raw=False):
        assert include_raw                                   # o classificador precisa do raw para ler os tokens
        self.estruturado = esquema
        return self

    def _msg(self, texto):
        return types.SimpleNamespace(text=texto, usage_metadata={"input_tokens": 700, "output_tokens": 40})

    async def ainvoke(self, entrada):
        if self.estruturado:
            parsed = self.estruturado(escopo="financas", pergunta_autonoma="x", destinos=["dados"])
            return {"raw": self._msg(""), "parsed": parsed, "parsing_error": None}
        return self._msg("junto")

    def invoke(self, prompt):
        return self._msg("Resposta do Especialista.")


def test_chamadas_reais_registram_tokens(registro, monkeypatch):
    import langchain_google_genai
    from especialista import agente
    monkeypatch.setenv("GOOGLE_API_KEY", "falsa")
    monkeypatch.setattr(grafo, "_llm", lambda: _GeminiFalso())
    monkeypatch.setattr(langchain_google_genai, "ChatGoogleGenerativeAI", _GeminiFalso)
    monkeypatch.setattr(agente.rag, "buscar", lambda p, k=4: [])

    c = asyncio.run(grafo.classificador_gemini()("quanto gastei?", "", "2026-12-01"))
    assert c.destinos == ["dados"]
    assert asyncio.run(grafo.redator_gemini()("p", "r")) == "junto"
    assert agente.perguntar("o que é rotativo?")["gerado_por"] == "gemini"

    eventos = {(e["componente"], e["etapa"]): e for e in _eventos(registro)}
    assert set(eventos) == {("orquestrador", "classificar"), ("orquestrador", "sintetizar"), ("especialista", "redigir")}
    assert all(e["tokens_entrada"] == 700 and e["tokens_saida"] == 40 and e["ok"] for e in eventos.values())
    assert eventos[("especialista", "redigir")]["prompt_versao"] == telemetria.versao_prompt(agente.PROMPT)
