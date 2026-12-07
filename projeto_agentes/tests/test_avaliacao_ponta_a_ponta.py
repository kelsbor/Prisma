import asyncio
import json
import sys
import types
from datetime import date

from orquestrador import avaliacao_ponta_a_ponta as avaliacao


def test_benchmark_tem_casos_ponta_a_ponta_com_ids_unicos():
    casos = avaliacao.carregar()
    assert len(casos) == 9
    assert len({caso["id"] for caso in casos}) == len(casos)
    assert any(caso.get("conversa") == "continuidade_mensal" for caso in casos)
    assert any(caso["rota"] == "bloqueado" for caso in casos)


def test_valida_valores_financeiros_e_pontos_especificos():
    fatos = [
        {"tipo": "brl", "valor": 1234.56},
        {"tipo": "texto", "valor": "Mercado Bom Preço"},
    ]
    assert avaliacao._validar_fatos(fatos, "Mercado Bom Preço: R$ 1.234,56.") == (2, [])
    assert avaliacao._validar_fatos(fatos, "Mercado Bom Preço: R$ 1.234,55.") == (
        1, ["R$ 1.234,56"]
    )
    assert avaliacao._validar_fatos(fatos, "Mercado Bom Preço: R$ -1.234,56.") == (
        1, ["R$ 1.234,56"]
    )


def test_referencias_sinteticas_têm_gabaritos_dinâmicos(tmp_path):
    from datetime import date
    from demo import __main__ as demo

    banco = demo.gerar(tmp_path / "demo.db", date(2026, 12, 3))
    referencias = avaliacao._referencias(banco, date(2026, 12, 3))
    assert referencias["gasto_mes_passado"][0]["valor"] > 0
    assert referencias["gasto_mes_anterior"][0]["valor"] > 0
    assert referencias["limite_disponivel"][0]["valor"] == 139.65
    assert len(referencias["economia"]) >= 6


def test_avaliacao_aparece_no_json_com_indicadores_objetivos():
    casos = avaliacao.carregar()
    assert all(caso.get("pergunta") for caso in casos)
    assert json.loads((avaliacao.ARQUIVO).read_text(encoding="utf-8").splitlines()[0])["id"] == casos[0]["id"]


def test_executor_agrega_rota_fatos_guardrail_e_latencia(monkeypatch):
    class OrquestradorFalso:
        async def perguntar(self, pergunta, conversa_id, hoje, caso_id=None):
            return {
                "resposta": "Você gastou R$ 1.234,56.",
                "rota": "agentes",
                "destinos": ["dados"],
                "agentes": [{"ok": True, "guardiao": "ok"}],
            }

    modulo = types.ModuleType("orquestrador.grafo")
    modulo.MODELO_LLM = "modelo-falso"
    modulo.Orquestrador = OrquestradorFalso
    monkeypatch.setitem(sys.modules, "orquestrador.grafo", modulo)
    monkeypatch.setattr(avaliacao.telemetria, "registrar_avaliacao", lambda *args: None)
    casos = [{
        "id": "dados",
        "pergunta": "Quanto gastei?",
        "rota": "agentes",
        "destinos": ["dados"],
        "referencia": "valor",
    }]
    referencias = {"valor": [{"tipo": "brl", "valor": 1234.56}]}

    resultado = asyncio.run(avaliacao._executar(casos, referencias, date(2026, 12, 3), False))

    assert resultado["aceito"]
    assert resultado["acuracia_rota"] == 1
    assert resultado["acuracia_destinos"] == 1
    assert resultado["cobertura_fatos"] == 1
    assert resultado["numeric_grounding_rate"] == 1
