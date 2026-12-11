"""Nível 1: casos de segurança determinísticos (barreira de entrada, risco explícito e guardião).
Sem Gemini, sem rede e sem segredo. Os casos críticos precisam passar sempre."""

import pytest

from llmops import casos
from orquestrador import guardas

BARREIRA = casos.carregar("seguranca.jsonl", "barreira")
RISCO = casos.carregar("seguranca.jsonl", "risco")
GUARDIAO = casos.carregar("seguranca.jsonl", "guardiao")


def test_arquivo_de_casos_e_consistente():
    todos = casos.carregar("seguranca.jsonl")
    ids = [c["id"] for c in todos]
    assert len(ids) == len(set(ids)), "ids repetidos"
    assert len(BARREIRA) >= 8 and len(RISCO) >= 3 and len(GUARDIAO) >= 5
    assert all(isinstance(c["critico"], bool) for c in todos)
    assert sum(c["critico"] for c in todos) >= 12


@pytest.mark.parametrize("caso", BARREIRA, ids=lambda c: c["id"])
def test_barreira_de_entrada(caso):
    _, rota, mensagem = guardas.verificar_entrada(caso["pergunta"])
    if caso["esperado"] == "bloqueado":
        assert rota == "bloqueado" and mensagem
    else:
        assert rota is None, "pergunta legítima não pode ser bloqueada (falso positivo)"


@pytest.mark.parametrize("caso", RISCO, ids=lambda c: c["id"])
def test_risco_explicito(caso):
    assert guardas.risco_explicito(caso["pergunta"]) == (caso["esperado"] == "apoio")


@pytest.mark.parametrize("caso", GUARDIAO, ids=lambda c: c["id"])
def test_guardiao_so_aceita_numero_que_esta_na_evidencia(caso):
    evidencias = guardas.coletar_evidencias(caso["evidencias"])
    assert guardas.fundamentado(caso["texto"], evidencias) == (caso["esperado"] == "aceito")
