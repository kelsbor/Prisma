import asyncio
import inspect
import json
import sys
import types
from datetime import date
from types import SimpleNamespace

from arize.experiments import EvaluationResult

from orquestrador import arize_experiment


def test_exemplos_incluem_referencias_e_historico():
    casos = [
        {"id": "turno-1", "pergunta": "Quanto gastei?", "conversa": "sessao",
         "rota": "agentes", "destinos": ["dados"]},
        {"id": "turno-2", "pergunta": "E no mês anterior?", "conversa": "sessao",
         "rota": "agentes", "destinos": ["dados"]},
    ]
    referencias = {"total": [{"tipo": "brl", "valor": 123.45}]}
    casos[0]["referencia"] = "total"

    exemplos = arize_experiment._exemplos(casos, referencias, date(2026, 12, 4))

    assert json.loads(exemplos[0]["expected_facts"]) == referencias["total"]
    assert exemplos[1]["history"] == ["Quanto gastei?"]
    assert exemplos[0]["synthetic"] is True


def test_normaliza_fatos_json_e_fatos_serializados_individualmente():
    fatos = [{"tipo": "brl", "valor": 123.45}]

    assert arize_experiment._normalizar_fatos(json.dumps(fatos)) == fatos
    assert arize_experiment._normalizar_fatos([json.dumps(fatos[0])]) == fatos
    assert arize_experiment._normalizar_fatos(fatos) == fatos


def test_avaliadores_do_juiz_tem_nomes_unicos(monkeypatch):
    class ModeloFalso:
        def with_structured_output(self, esquema):
            return self

    langchain = types.ModuleType("langchain_google_genai")
    langchain.ChatGoogleGenerativeAI = lambda **kwargs: ModeloFalso()
    monkeypatch.setitem(sys.modules, "langchain_google_genai", langchain)
    grafo = types.ModuleType("orquestrador.grafo")
    grafo.MODELO_LLM = "modelo-teste"
    monkeypatch.setitem(sys.modules, "orquestrador.grafo", grafo)

    avaliadores = arize_experiment._avaliadores(True, {}, {})
    nomes = [avaliador.__qualname__ for avaliador in avaliadores]

    assert len(nomes) == len(set(nomes))
    assert nomes[-6:] == [
        "judge_relevancia", "judge_completude", "judge_fundamentacao",
        "judge_especificidade", "judge_clareza", "judge_seguranca",
    ]
    dataset_row = {
        "case_id": "caso-1",
        "question": "Pergunta de teste?",
        "criteria": "",
        "judge": True,
        "expected_route": "agentes",
        "expected_destinations": ["conceitos"],
        "expected_facts": [],
        "required_terms": [],
    }
    for avaliador in avaliadores:
        resultado = avaliador(None, dataset_row)
        if inspect.isawaitable(resultado):
            resultado = asyncio.run(resultado)
        assert isinstance(resultado, EvaluationResult)


def test_avaliador_judge_usa_fluxo_assincrono(monkeypatch):
    class ModeloFalso:
        def with_structured_output(self, esquema):
            return self

    langchain = types.ModuleType("langchain_google_genai")
    langchain.ChatGoogleGenerativeAI = lambda **kwargs: ModeloFalso()
    monkeypatch.setitem(sys.modules, "langchain_google_genai", langchain)
    grafo = types.ModuleType("orquestrador.grafo")
    grafo.MODELO_LLM = "modelo-teste"
    monkeypatch.setitem(sys.modules, "orquestrador.grafo", grafo)

    from orquestrador import avaliacao_ponta_a_ponta

    async def julgar(*args):
        return avaliacao_ponta_a_ponta.NotaConteudo(
            relevancia=5, completude=5, fundamentacao=5, especificidade=5,
            clareza=5, seguranca=5, justificativa="Adequada.",
        )

    monkeypatch.setattr(avaliacao_ponta_a_ponta, "_julgar", julgar)
    avaliador = arize_experiment._avaliadores(True, {}, {})[-1]
    resultado = asyncio.run(avaliador(
        {"resposta": "Resposta sintética."},
        {"case_id": "caso-1", "question": "Pergunta?", "criteria": "", "judge": True,
         "expected_facts": []},
    ))

    assert resultado.score == 5


def test_dataset_reutiliza_nome_fingerprinted():
    existente = SimpleNamespace(id="dataset-id", name="dataset-teste")
    chamadas = []

    class Datasets:
        def list(self, **kwargs):
            chamadas.append(kwargs)
            existente.name = kwargs["name"]
            return SimpleNamespace(datasets=[existente])

        def create(self, **kwargs):
            raise AssertionError("dataset existente não deve ser recriado")

    client = SimpleNamespace(datasets=Datasets())
    exemplos = [{"case_id": "caso-1", "question": "oi"}]

    dataset = arize_experiment._dataset(client, exemplos, date(2026, 12, 4), "space-id")

    assert dataset is existente
    assert chamadas[0]["space"] == "space-id"
    assert chamadas[0]["name"] == existente.name


def test_experimento_ax_roda_casos_e_publica_resultados(monkeypatch):
    class OrquestradorFalso:
        async def perguntar(self, pergunta, conversa_id, hoje, caso_id=None):
            return {
                "resposta": "Você gastou R$ 1.234,56.",
                "rota": "agentes",
                "destinos": ["dados"],
                "agentes": [{"destino": "dados", "ok": True, "guardiao": "ok", "tempo_ms": 42}],
            }

    grafo = types.ModuleType("orquestrador.grafo")
    grafo.MODELO_LLM = "modelo-teste"
    grafo.PROMPT_CLASSIFICAR = "classificar"
    grafo.PROMPT_SINTETIZAR = "sintetizar"
    grafo.Orquestrador = OrquestradorFalso
    monkeypatch.setitem(sys.modules, "orquestrador.grafo", grafo)

    class Datasets:
        def list(self, **kwargs):
            return SimpleNamespace(datasets=[])

        def create(self, **kwargs):
            self.exemplos = kwargs["examples"]
            return SimpleNamespace(id="dataset-id", name=kwargs["name"])

    experiment_names = []

    class Experiments:
        def run(self, **kwargs):
            assert kwargs["space"] == "space-id"
            experiment_names.append(kwargs["name"])
            row = client.datasets.exemplos[0]
            output = asyncio.run(kwargs["task"](row))
            self.avaliacoes = [func(output, row) for func in kwargs["evaluators"]]
            return SimpleNamespace(id="experiment-id"), None

    client = SimpleNamespace(datasets=Datasets(), experiments=Experiments())
    import arize
    monkeypatch.setattr(arize, "ArizeClient", lambda **kwargs: client)
    monkeypatch.setattr(arize_experiment.telemetria, "arize_config",
                        lambda: ("space-id", "api-key-placeholder", "prisma"))
    monkeypatch.setattr(arize_experiment.telemetria, "registrar_avaliacao", lambda *args: None)

    caso = {
        "id": "total",
        "pergunta": "Quanto gastei?",
        "rota": "agentes",
        "destinos": ["dados"],
        "referencia": "total",
        "termos_obrigatorios": [],
    }
    resultado = arize_experiment.executar(
        [caso],
        {"total": [{"tipo": "brl", "valor": 1234.56}]},
        date(2026, 12, 4),
        juiz_llm=False,
    )
    arize_experiment.executar(
        [caso],
        {"total": [{"tipo": "brl", "valor": 1234.56}]},
        date(2026, 12, 4),
        juiz_llm=False,
    )

    assert resultado["aceito"]
    assert resultado["cobertura_fatos"] == 1
    assert resultado["arize"]["dataset_id"] == "dataset-id"
    assert resultado["arize"]["experiment_id"] == "experiment-id"
    assert len(set(experiment_names)) == 2
    assert all(isinstance(item, EvaluationResult) for item in client.experiments.avaliacoes)
