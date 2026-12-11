"""Especialista sem internet: manutenção da RAG (com embeddings falsos) e resumo do banco da Pluggy."""

import json
from datetime import date
import os
import tempfile
from pathlib import Path

BASE = Path(tempfile.mkdtemp(prefix="prisma-base-"))
os.environ["PRISMA_BASE"] = str(BASE)

import pytest  # noqa: E402

from especialista import agente, dados, rag  # noqa: E402


def _escrever(nome, paginas):
    (BASE / nome).write_text("\n".join(json.dumps({"arquivo": nome, "pagina": i + 1, "texto": t}, ensure_ascii=False)
                                       for i, t in enumerate(paginas)), encoding="utf-8")


def test_manutencao_da_rag():
    texto = "O cheque especial é um empréstimo automático da conta corrente, com juros altos e IOF. " * 3
    _escrever("A.jsonl", [texto, "curto", "Reserva de emergência é dinheiro guardado para imprevistos. " * 3])
    _escrever("A.backup.jsonl", [texto])                       # backup: ignorado
    (BASE / "copia.jsonl").write_bytes((BASE / "A.jsonl").read_bytes())    # cópia idêntica: ignorada

    r = rag.indexar()
    assert r["arquivos"] == 1 and r["indexados_agora"] == 1 and r["pedacos"] == 2   # cópia idêntica e página curta fora
    assert rag.indexar()["indexados_agora"] == 0                                    # nada mudou: nada refeito

    _escrever("B.jsonl", ["O rotativo do cartão cobra juros sobre o saldo que não foi pago na fatura. " * 3])
    r = rag.indexar()
    assert r["indexados_agora"] == 1 and r["indexados"] == 2

    (BASE / "A.jsonl").unlink()
    (BASE / "copia.jsonl").unlink()
    r = rag.indexar()
    assert r["removidos"] == 1 and r["pedacos"] == 1
    trechos = rag.buscar("rotativo", k=3)
    assert [t["fonte"] for t in trechos] == ["B"] and trechos[0]["pagina"] == 1


def test_resumo_do_banco_da_pluggy(banco_app):
    r = dados.resumo("2026-10", hoje=date(2026, 11, 18))
    assert r["entradas"] == 5000.0 and r["gastos"] == 349.5          # a fatura (transferência) não conta como gasto
    assert r["saldo_do_mes"] == 4650.5 and r["maiores_gastos_por_categoria"][0]["categoria"] == "Supermercado"
    assert r["meses_com_dados"] == ["2026-10"]                          # a parcela futura fica de fora
    assert {c["tipo"] for c in r["contas"]} == {"conta", "cartão"} and r["contas"][0]["conta"] == "Conta"


def test_sem_banco_da_pluggy(tmp_path, monkeypatch):
    monkeypatch.setattr(dados, "BANCO_APP", tmp_path / "nao-existe.db")
    with pytest.raises(dados.SemDados, match="prisma.sh pluggy"):
        dados.resumo()


def test_perguntar_sem_chave_devolve_trechos():
    r = agente.perguntar("o que é rotativo?")
    assert r["gerado_por"].startswith("sem Gemini") and "trechos" in r


def test_prompt_fica_registrado(monkeypatch):
    from especialista import log_prompts
    antes = len(log_prompts.ultimos(1000))
    agente.perguntar("o que é cheque especial?", {"saldo": -10.0})
    reg = log_prompts.ultimos(1)[0]
    assert len(log_prompts.ultimos(1000)) == antes + 1
    assert reg["pergunta"] == "o que é cheque especial?"
    assert "## PERGUNTA\no que é cheque especial?" in reg["prompt"] and "'saldo': -10.0" in reg["prompt"]
    assert reg["enviado_ao_gemini"] is False and reg["gerado_por"].startswith("sem Gemini")

    monkeypatch.setenv("PRISMA_LOG_PROMPTS", "0")              # desligado: nada é gravado
    agente.perguntar("outra pergunta")
    assert len(log_prompts.ultimos(1000)) == antes + 1


def test_embeddings_lexicos_aproximam_textos_do_mesmo_assunto():
    e = rag.EmbeddingsLexicos()
    q = e.embed_query("Como funciona o cheque especial?")
    perto = e.embed_query("O cheque especial é um limite de crédito ligado à conta corrente.")
    longe = e.embed_query("Receita de bolo de chocolate com cobertura.")
    cos = lambda a, b: sum(x * y for x, y in zip(a, b))
    assert cos(q, perto) > 0.2 > cos(q, longe)


def test_avaliacao_da_busca(monkeypatch):
    from especialista import avaliacao
    respostas = {
        "rotativo?": [{"fonte": "F", "pagina": 1, "nota": 0.8, "arquivo": "outro.jsonl"},
                      {"fonte": "F", "pagina": 2, "nota": 0.7, "arquivo": "cartao.jsonl"}],
        "cheque?": [{"fonte": "F", "pagina": 1, "nota": 0.9, "arquivo": "cheque.jsonl"}],
        "futebol?": [{"fonte": "F", "pagina": 1, "nota": 0.3, "arquivo": "outro.jsonl"}],
    }
    monkeypatch.setattr(rag, "buscar", lambda p, k=4: respostas[p])
    r = avaliacao.avaliar(4, [{"pergunta": "rotativo?", "esperado": ["cartao"]},
                              {"pergunta": "cheque?", "esperado": ["cheque"]},
                              {"pergunta": "futebol?", "esperado": []}])
    assert r["acerto@1"] == 0.5 and r["acerto@4"] == 1.0 and r["mrr"] == 0.75
    assert r["notas_acertos"] == [0.7, 0.9] and r["notas_fora_do_tema"] == [0.3, 0.3]
    assert 0.3 < r["nota_minima_sugerida"] <= 0.7                      # separa acertos de fora do tema
    assert len(avaliacao.carregar()) >= 20                               # o conjunto de perguntas do projeto


def test_resumo_usa_o_ultimo_mes_quando_o_atual_esta_vazio(banco_app):
    r = dados.resumo(hoje=date(2026, 11, 1))                            # dia 1º: novembro ainda sem lançamentos
    assert r["periodo"] == "2026-10" and "2026-11" in r["observacao"]
    assert r["gastos"] == 349.5


def test_resumo_aponta_onde_economizar(tmp_path, monkeypatch):
    import sqlite3
    from conftest import COLUNAS
    linhas = []
    for mes in ("08", "09", "10"):                                      # assinatura todo mês + delivery
        linhas.append((f"n{mes}", f"2026-{mes}-05", 2026, int(mes), "NETFLIX", "Netflix", -5590, -55.9, "x",
                       "Streaming", 0, None, "gasto", 55.9, 0, "Cartão", "cartao", "Banco X", 0, None, None))
        for k in range(4):
            linhas.append((f"i{mes}{k}", f"2026-{mes}-1{k}", 2026, int(mes), "IFOOD", "iFood", -6000, -60.0, "y",
                           "Delivery", 0, None, "gasto", 60.0, 0, "Cartão", "cartao", "Banco X", 0, None, None))
    linhas.append(("p1", "2027-01-10", 2027, 1, "TV 3/10", "Loja", -20000, -200.0, "z", "Eletrônicos", 0, None,
                   "gasto", 200.0, 0, "Cartão", "cartao", "Banco X", 0, 3, 10))
    caminho = tmp_path / "prisma.db"
    con = sqlite3.connect(caminho)
    con.execute(f"CREATE TABLE base ({COLUNAS})")
    con.executemany(f"INSERT INTO base VALUES ({', '.join('?' * 21)})", linhas)
    con.execute("CREATE VIEW vw_registers AS SELECT * FROM base")
    con.execute("CREATE TABLE account_dim (id, itemId, type, name, balanceCents, creditLimitCents, availableLimitCents)")
    con.execute("INSERT INTO account_dim VALUES ('k1', 'i1', 'CREDIT', 'Cartão', 80000, 80000, 0)")
    con.commit()
    con.close()
    monkeypatch.setattr(dados, "BANCO_APP", caminho)

    r = dados.resumo(hoje=date(2026, 10, 31))
    u = r["ultimos_90_dias"]
    assert u["onde_mais_gasta"][0]["categoria"] == "Delivery" and u["onde_mais_gasta"][0]["total"] == 720.0
    assert u["estabelecimentos"][0]["onde"] == "iFood" and u["estabelecimentos"][0]["compras"] == 12
    assert {g["onde"] for g in r["gastos_recorrentes"]} >= {"Netflix", "iFood"}
    ifood = next(g for g in r["gastos_recorrentes"] if g["onde"] == "iFood")
    assert ifood["media_por_mes"] == 240.0 and ifood["compras"] == 12   # 4 pedidos de R$ 60 por mês, não R$ 60
    assert r["parcelas_futuras"] == {"total": 200.0, "quantidade": 1}
    assert r["contas"][0]["uso_do_limite_pct"] == 100.0                 # cartão no limite


def test_dados_formatados_para_o_gemini_e_o_guardiao(banco_app):
    from especialista.formato import formatar
    from orquestrador import guardas
    r = dados.resumo("2026-10", hoje=date(2026, 11, 18))
    texto = formatar(r)
    assert "entradas R$ 5.000,00" in texto and "gastos R$ 349,50" in texto
    assert "uso do limite 16,4%" in texto and "Parcelas futuras: R$ 50,00" in texto
    evidencias = guardas.coletar_evidencias(r, texto)
    assert guardas.fundamentado("Você gastou R$ 349,50 e já usa 16,4% do limite.", evidencias)
    assert not guardas.fundamentado("Você gastou R$ 349.50 no mês.", evidencias)   # formato errado é descartado
    assert formatar({"erro": "sem banco"}).startswith("(indisponíveis")


def test_resumo_mostra_juros_e_tarifas(tmp_path, monkeypatch):
    import sqlite3
    from conftest import COLUNAS
    from especialista.formato import formatar
    linhas = [("j1", "2026-10-25", 2026, 10, "JUROS CHEQUE ESPECIAL", None, -1990, -19.9, "18010000",
               "Juros do cheque especial", 0, None, "gasto", 19.9, 0, "Conta", "conta", "Banco X", 0, None, None),
              ("j2", "2026-10-26", 2026, 10, "IOF ADICIONAL", None, -310, -3.1, "x", "Impostos", 0, None,
               "gasto", 3.1, 0, "Conta", "conta", "Banco X", 0, None, None)]
    caminho = tmp_path / "prisma.db"
    con = sqlite3.connect(caminho)
    con.execute(f"CREATE TABLE base ({COLUNAS})")
    con.executemany(f"INSERT INTO base VALUES ({', '.join('?' * 21)})", linhas)
    con.execute("CREATE VIEW vw_registers AS SELECT * FROM base")
    con.commit()
    con.close()
    monkeypatch.setattr(dados, "BANCO_APP", caminho)
    r = dados.resumo(hoje=date(2026, 10, 31))
    assert r["juros_e_tarifas_90_dias"]["total"] == 23.0
    assert "Juros e tarifas pagos (90 dias): R$ 23,00" in formatar(r)


def test_dados_ficticios_para_testes_com_usuarios(tmp_path, monkeypatch):
    import sys
    from demo.__main__ import gerar
    banco = gerar(tmp_path / "demo" / "prisma.db", hoje=date(2026, 12, 9))
    for nome in ("gerar_banco", "configuracao"):                       # o gerador importa o agente-sql
        sys.modules.pop(nome, None)
    monkeypatch.setattr(dados, "BANCO_APP", banco)
    r = dados.resumo(hoje=date(2026, 12, 9))
    assert r["entradas"] == 3200.0 and r["juros_e_tarifas_90_dias"]["total"] > 0
    assert r["parcelas_futuras"]["quantidade"] > 0 and r["contas"][1]["uso_do_limite_pct"] == 93.0
    assert r["ultimos_90_dias"]["estabelecimentos"]                       # há onde apontar economia


def test_resposta_sem_cumprimento_nem_apresentacao():
    from especialista.agente import sem_saudacao
    assert sem_saudacao("Olá! Sou o especialista financeiro do Prisma. Pague a fatura inteira.") == "Pague a fatura inteira."
    assert sem_saudacao("Olá! Aqui é o especialista financeiro do Prisma. A decisão é sua.\n\nPoupe 10%.") \
        == "A decisão é sua.\n\nPoupe 10%."
    assert sem_saudacao("Oi, tudo bem? poupe todo mês.") == "Poupe todo mês."
    assert sem_saudacao("Sou o seu especialista. ok") == "Ok"
    assert sem_saudacao("Pague a fatura inteira.") == "Pague a fatura inteira."
