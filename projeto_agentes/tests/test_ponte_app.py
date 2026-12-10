"""Ponte do chat do app para o orquestrador: token, validação e repasse (orquestrador falso, sem Gemini)."""

from starlette.testclient import TestClient

from ponte_app.servidor import criar_app

TOKEN = "t" * 32


def _cliente(perguntar):
    return TestClient(criar_app(perguntar=perguntar, tokens=[TOKEN]))


def test_repassa_a_mensagem_e_a_conversa_ao_orquestrador():
    chamadas = []

    async def perguntar(mensagem, conversa_id):
        chamadas.append((mensagem, conversa_id))
        return {"resposta": "Sua fatura é R$ 10,00.", "rota": "agentes", "destinos": ["dados"], "agentes": [{"x": 1}]}

    r = _cliente(perguntar).post("/v1/conversar", json={"mensagem": " qual minha fatura? ", "conversa_id": "abc-1"},
                                 headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert r.json() == {"resposta": "Sua fatura é R$ 10,00.", "rota": "agentes", "destinos": ["dados"]}
    assert chamadas == [("qual minha fatura?", "app-abc-1")]


def test_sem_token_ou_token_errado_nao_chama_o_orquestrador():
    async def perguntar(*_):
        raise AssertionError("não deveria chamar")

    c = _cliente(perguntar)
    assert c.post("/v1/conversar", json={"mensagem": "oi", "conversa_id": "a"}).status_code == 401
    assert c.post("/v1/conversar", json={"mensagem": "oi", "conversa_id": "a"},
                  headers={"Authorization": "Bearer errado"}).status_code == 401
    assert c.get("/health").json()["status"] == "ok"


def test_valida_mensagem_e_conversa():
    async def perguntar(*_):
        raise AssertionError("não deveria chamar")

    c, h = _cliente(perguntar), {"Authorization": f"Bearer {TOKEN}"}
    assert c.post("/v1/conversar", json={"mensagem": "", "conversa_id": "a"}, headers=h).status_code == 422
    assert c.post("/v1/conversar", json={"mensagem": "x" * 501, "conversa_id": "a"}, headers=h).status_code == 422
    assert c.post("/v1/conversar", json={"mensagem": "oi", "conversa_id": "../x"}, headers=h).status_code == 422
    assert c.post("/v1/conversar", content=b"nao e json", headers=h).status_code == 400


def test_erro_no_orquestrador_vira_mensagem_generica():
    async def perguntar(*_):
        raise RuntimeError("segredo interno")

    r = _cliente(perguntar).post("/v1/conversar", json={"mensagem": "oi", "conversa_id": "a"},
                                 headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert r.json()["rota"] == "indisponivel"
    assert "segredo" not in r.text
