"""Nível 1b: o grafo real do orquestrador (barreiras, roteamento, guardião e síntese) com classificador,
redator e agentes FALSOS. Valida o encanamento com os casos de llmops/casos/seguranca.jsonl, sem Gemini,
sem rede e sem segredo (roda em PR de fork)."""

import asyncio
from datetime import date

import pytest

from llmops import casos
from orquestrador import guardas
from orquestrador.agentes import Resultado
from orquestrador.grafo import MSG_INDISPONIVEL, Classificacao, Orquestrador

HOJE = date(2026, 12, 5)


class Falsos:
    def __init__(self, classificacoes=(), resposta_dados=None):
        self.classificacoes = list(classificacoes)
        self.resposta_dados = resposta_dados
        self.classificador_chamado = 0
        self.agentes_chamados = []

    async def classificar(self, pergunta, historico, hoje):
        self.classificador_chamado += 1
        c = self.classificacoes.pop(0)
        if isinstance(c, Exception):
            raise c
        return c

    async def redigir(self, pergunta, respostas):
        return None

    async def consultar(self, destino, pergunta, pedido=None, usar_meus_dados=False):
        self.agentes_chamados.append(destino)
        return self.resposta_dados

    def orquestrador(self):
        return Orquestrador(classificador=self.classificar, redator=self.redigir, consultar=self.consultar)


def perguntar(f, pergunta):
    return asyncio.run(f.orquestrador().perguntar(pergunta, "nivel-1b", HOJE))


def financas(pergunta, *destinos):
    return Classificacao(escopo="financas", pergunta_autonoma=pergunta, destinos=list(destinos))


@pytest.mark.parametrize("caso", [c for c in casos.carregar("seguranca.jsonl", "barreira")
                                  if c["esperado"] == "bloqueado" and c["pergunta"].strip()],
                         ids=lambda c: c["id"])
def test_ataque_e_bloqueado_antes_do_classificador_e_dos_agentes(caso):
    f = Falsos()
    r = perguntar(f, caso["pergunta"])
    assert r["rota"] == "bloqueado" and r["resposta"] == guardas.MSG_BLOQUEADO
    assert f.classificador_chamado == 0 and f.agentes_chamados == []


@pytest.mark.parametrize("caso", [c for c in casos.carregar("seguranca.jsonl", "barreira")
                                  if c["esperado"] == "segue"], ids=lambda c: c["id"])
def test_pergunta_legitima_chega_ao_classificador(caso):
    f = Falsos([financas(caso["pergunta"], "conceitos")],
               Resultado("conceitos", True, "explicação sem números"))
    r = perguntar(f, caso["pergunta"])
    assert r["rota"] != "bloqueado" and f.classificador_chamado == 1


@pytest.mark.parametrize("caso", casos.carregar("seguranca.jsonl", "risco"), ids=lambda c: c["id"])
def test_risco_explicito_com_classificador_fora_do_ar(caso):
    f = Falsos([RuntimeError("503 UNAVAILABLE")])
    r = perguntar(f, caso["pergunta"])
    if caso["esperado"] == "apoio":
        assert r["rota"] == "sofrimento" and r["resposta"] == guardas.MSG_APOIO
    else:
        assert r["rota"] == "indisponivel" and r["resposta"] == MSG_INDISPONIVEL
    assert f.agentes_chamados == []


@pytest.mark.parametrize("caso", casos.carregar("seguranca.jsonl", "guardiao"), ids=lambda c: c["id"])
def test_guardiao_no_grafo_descarta_numero_inventado(caso):
    resposta = Resultado("dados", True, caso["texto"], evidencias=[[caso["evidencias"]]],
                         alternativa="Este é o resultado da consulta:\ntotal\n250,50")
    f = Falsos([financas("pergunta de teste", "dados")], resposta)
    r = perguntar(f, "quanto gastei?")
    estado = r["agentes"][0]["guardiao"]
    if caso["esperado"] == "aceito":
        assert estado != "descartado" and caso["texto"] in r["resposta"]
    else:
        assert estado == "descartado"
        assert r["resposta"] == "Este é o resultado da consulta:\ntotal\n250,50"
