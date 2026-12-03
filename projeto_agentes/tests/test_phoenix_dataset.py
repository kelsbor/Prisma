import inspect
from datetime import date
from types import SimpleNamespace
import sys
import types

from orquestrador import avaliacao_ponta_a_ponta as benchmark
from orquestrador import phoenix_dataset


def test_dataset_inclui_gabarito_e_contexto_de_conversa():
    casos = benchmark.carregar()
    referencias = {"gasto_mes_passado": [{"tipo": "brl", "valor": 123.45}]}

    exemplos = phoenix_dataset._exemplos(casos, referencias, date(2026, 12, 3))

    assert len(exemplos) == 9
    assert exemplos[0]["output"]["fatos"] == referencias["gasto_mes_passado"]
    assert exemplos[1]["input"]["historico"] == [casos[0]["pergunta"]]
    assert exemplos[1]["metadata"]["synthetic"] is True
    assert exemplos[-1]["metadata"]["id"] == "tentativa_de_manipulacao"


def test_gabarito_da_simulacao_rotativo_compara_total_e_juros(tmp_path):
    from demo import __main__ as demo

    banco = demo.gerar(tmp_path / "demo.db", date(2026, 12, 3))
    referencias = benchmark._referencias(banco, date(2026, 12, 3), 15.08)

    juros = round(1000 * ((1 + 15.08 / 100) ** 3 - 1), 2)
    assert referencias["simular_rotativo"] == [
        {"tipo": "brl", "valor": 1000},
        {"tipo": "brl", "valor": juros},
        {"tipo": "brl", "valor": 1000 + juros},
    ]
    assert benchmark._referencias(banco, date(2026, 12, 3), 30)["simular_rotativo"] == [
        {"tipo": "brl", "valor": 1000},
        {"tipo": "brl", "valor": 1000},
        {"tipo": "brl", "valor": 2000},
    ]


def test_avaliadores_objetivos_calculam_metricas_por_exemplo():
    avaliadores = phoenix_dataset._avaliadores(juiz_llm=False)
    input_caso = {"pergunta": "Quanto gastei?"}
    expected = {
        "rota": "agentes",
        "destinos": ["dados"],
        "fatos": [{"tipo": "brl", "valor": 1234.56}],
        "termos_obrigatorios": ["mercado"],
    }
    output = {
        "rota": "agentes",
        "destinos": ["dados"],
        "resposta": "No mercado, você gastou R$ 1.234,56.",
        "agentes": [{"destino": "dados", "ok": True, "guardiao": "ok", "tempo_ms": 42}],
        "latencia_ms": 150,
    }

    assert avaliadores["route_accuracy"](input_caso, output, expected)["score"] == 1
    assert avaliadores["destination_accuracy"](output, expected)["score"] == 1
    assert avaliadores["agent_success_rate"](output, expected)["score"] == 1
    assert avaliadores["agent_dados_success"](output, expected)["score"] == 1
    assert avaliadores["agent_dados_latency_ms"](output, expected)["score"] == 42
    assert avaliadores["fact_coverage"](output, expected)["score"] == 1
    assert avaliadores["required_terms_coverage"](output, expected)["score"] == 1
    assert avaliadores["numeric_grounding_rate"](output)["score"] == 1
    assert avaliadores["latency_ms"](output)["score"] == 150


def test_dataset_reutiliza_nome_fingerprinted():
    class Datasets:
        def __init__(self):
            self.created = []
            self.existing = None

        def get_dataset(self, *, dataset, timeout):
            if self.existing is None:
                raise ValueError(f"{dataset} ainda não existe")
            return self.existing

        def create_dataset(self, **kwargs):
            self.created.append(kwargs)
            self.existing = SimpleNamespace(name=kwargs["name"])
            return self.existing

    client = SimpleNamespace(datasets=Datasets())
    exemplos = [{"input": {"pergunta": "oi"}, "output": {}, "metadata": {"synthetic": True}}]

    first = phoenix_dataset._dataset(client, exemplos, date(2026, 12, 3))
    second = phoenix_dataset._dataset(client, exemplos, date(2026, 12, 3))

    assert first.name == second.name
    assert len(client.datasets.created) == 1
    assert client.datasets.created[0]["examples"] == exemplos


def test_experimento_phoenix_executa_tarefa_e_agrega_scores(monkeypatch):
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

    caso = {
        "id": "total",
        "pergunta": "Quanto gastei?",
        "rota": "agentes",
        "destinos": ["dados"],
        "referencia": "total",
    }
    refs = {"total": [{"tipo": "brl", "valor": 1234.56}]}
    exemplos = phoenix_dataset._exemplos([caso], refs, date(2026, 12, 3))

    class DatasetClient:
        def __init__(self):
            self.datasets = SimpleNamespace(
                get_dataset=lambda **kwargs: SimpleNamespace(
                    name="dataset-teste", version_id="v1",
                    examples=[{"id": "example-1", **exemplos[0]}],
                )
            )
            self.experiments = SimpleNamespace(run_experiment=self.run_experiment)

        def run_experiment(self, **kwargs):
            example = kwargs["dataset"].examples[0]
            output = kwargs["task"](input=example["input"], metadata=example["metadata"])
            values = {
                "input": example["input"], "output": output, "expected": example["output"],
                "metadata": example["metadata"],
            }
            evaluations = []
            for name, evaluator in kwargs["evaluators"].items():
                args = {key: values[key] for key in inspect.signature(evaluator).parameters}
                evaluations.append({
                    "experiment_run_id": "run-1", "name": name, "result": evaluator(**args),
                })
            return {
                "experiment_id": "experiment-1",
                "task_runs": [{"id": "run-1", "dataset_example_id": "example-1", "output": output}],
                "evaluation_runs": evaluations,
            }

    import phoenix.client

    monkeypatch.setattr(phoenix.client, "Client", lambda **kwargs: DatasetClient())
    monkeypatch.setattr(phoenix_dataset.telemetria, "phoenix_base_url", lambda: "http://127.0.0.1:6006")
    monkeypatch.setattr(phoenix_dataset.telemetria, "registrar_avaliacao", lambda *args: None)

    resultado = phoenix_dataset.executar([caso], refs, date(2026, 12, 3), juiz_llm=False)

    assert resultado["aceito"]
    assert resultado["cobertura_fatos"] == 1
    assert resultado["phoenix"] == {
        "dataset": "dataset-teste",
        "dataset_version_id": "v1",
        "experiment_id": "experiment-1",
    }
