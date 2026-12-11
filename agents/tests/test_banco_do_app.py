"""Conversão do banco do PrismaAPP (Room) no banco do agente-sql, e o envio pela ponte."""

import sqlite3

import pytest
from starlette.testclient import TestClient

from ponte_app import banco_do_app
from ponte_app.servidor import criar_app

TOKEN = "t" * 32
DIA = 20430          # 2025-12-08
ESQUEMA_DO_APP = """
CREATE TABLE item_dim (id TEXT PRIMARY KEY, connectorName TEXT, connectorImageUrl TEXT, status TEXT,
  executionStatus TEXT, lastUpdatedAt INTEGER, nextAutoSyncAt INTEGER, consentExpiresAt INTEGER, errorCode TEXT,
  lastSyncAt INTEGER, bankName TEXT);
CREATE TABLE account_dim (id TEXT PRIMARY KEY, itemId TEXT NOT NULL, type TEXT NOT NULL, subtype TEXT, name TEXT NOT NULL,
  numberMasked TEXT, balanceCents INTEGER NOT NULL, currencyCode TEXT NOT NULL, creditLimitCents INTEGER,
  availableLimitCents INTEGER, balanceDueDateEpochDay INTEGER);
CREATE TABLE transaction_fact (id TEXT PRIMARY KEY, accountId TEXT NOT NULL, dateEpochDay INTEGER NOT NULL,
  dateTimeMillis INTEGER NOT NULL, description TEXT NOT NULL, descriptionRaw TEXT, amountCents INTEGER NOT NULL,
  rawAmountCents INTEGER NOT NULL, currencyCode TEXT NOT NULL, type TEXT NOT NULL, status TEXT NOT NULL,
  pluggyCategoryId TEXT, pluggyCategory TEXT, merchantName TEXT, installmentNumber INTEGER, totalInstallments INTEGER,
  updatedAtMillis INTEGER);
CREATE TABLE category_dim (id TEXT PRIMARY KEY, name TEXT NOT NULL, originalName TEXT);
CREATE TABLE category_override (transactionId TEXT PRIMARY KEY, categoryId TEXT NOT NULL, updatedAtMillis INTEGER NOT NULL);
"""


@pytest.fixture
def banco_app(tmp_path):
    caminho = tmp_path / "app.db"
    b = sqlite3.connect(caminho)
    b.executescript(ESQUEMA_DO_APP)
    b.execute("INSERT INTO item_dim (id, connectorName, bankName) VALUES ('i1', 'MeuPluggy', 'Banco X')")
    b.execute("INSERT INTO account_dim VALUES ('c1', 'i1', 'BANK', 'CHECKING_ACCOUNT', 'Conta', NULL, 150000, 'BRL', NULL, NULL, NULL)")
    b.execute("INSERT INTO account_dim VALUES ('k1', 'i1', 'CREDIT', 'CREDIT_CARD', 'Cartão', NULL, 9900, 'BRL', 500000, 400000, NULL)")
    b.executemany("INSERT INTO category_dim VALUES (?, ?, ?)", [
        ("10000000", "Supermercado", "Groceries"), ("08000000", "Compras", "Shopping"),
        ("08010000", "Compras online", "Online shopping")])
    b.executemany("INSERT INTO transaction_fact VALUES (?, ?, ?, 0, ?, NULL, ?, ?, 'BRL', ?, 'POSTED', ?, ?, ?, NULL, NULL, NULL)", [
        ("t1", "k1", DIA, "MERCADO BOM", -25050, 25050, "DEBIT", "10000000", "Groceries", "Bom"),
        ("t2", "k1", DIA, "LOJA ONLINE", -9900, 9900, "DEBIT", "08010000", "Online shopping", None),
        ("t3", "c1", DIA, "SALARIO", 500000, 500000, "CREDIT", None, None, None),
    ])
    b.execute("INSERT INTO category_override VALUES ('t2', '10000000', 0)")   # escolhida à mão no app
    b.commit()
    b.close()
    return caminho


def test_converte_com_os_dados_e_as_categorias_do_app(banco_app, tmp_path):
    destino = tmp_path / "agente.db"
    resumo = banco_do_app.converter(banco_app, destino, banco_pc=None)
    assert resumo == {"contas": 2, "transacoes": 3, "faturas": 0, "categorias_manuais": 1, "conexoes": 1}
    a = sqlite3.connect(destino)
    # t2 foi recategorizada no app para Supermercado: o agente também vê assim
    assert a.execute("SELECT COUNT(*), ROUND(SUM(valor_gasto), 2) FROM vw_registers "
                     "WHERE grupo_categoria = 'Supermercado'").fetchone() == (2, 349.5)
    assert a.execute("SELECT data FROM vw_registers WHERE transacao_id = 't1'").fetchone() == ("2025-12-08",)
    assert a.execute("SELECT valor_entrada FROM vw_registers WHERE transacao_id = 't3'").fetchone() == (5000.0,)
    assert a.execute("SELECT saldo FROM vw_contas WHERE tipo_conta = 'conta'").fetchone() == (1500.0,)
    # árvore deduzida pelo código quando não há o banco do PC
    assert a.execute("SELECT categoria_pai_id FROM category_dim WHERE id = '08010000'").fetchone() == ("08000000",)


def test_faturas_e_campos_extras_vem_do_banco_do_pc(banco_app, tmp_path):
    pc = tmp_path / "pc.db"
    b = sqlite3.connect(pc)
    from ponte_app.banco_do_app import _gerar_banco
    _gerar_banco().preparar_esquema(b)
    b.execute("INSERT INTO bill_fact VALUES ('f1', 'k1', '2025-12-01', '2025-12-10', 35000, 5000, NULL, 'BRL')")
    b.execute("INSERT INTO bill_fact VALUES ('f9', 'outra', '2025-12-01', '2025-12-10', 1, 1, NULL, 'BRL')")
    b.execute("INSERT INTO account_dim (id, item_id, tipo, nome, moeda, saldo_centavos, pagamento_minimo_centavos) "
              "VALUES ('k1', 'i1', 'CREDIT', 'Cartão', 'BRL', 0, 5000)")
    b.execute("INSERT INTO transaction_fact (id, conta_id, fatura_id, chave_estavel, data, data_hora, descricao, "
              "valor_centavos, valor_api_centavos, moeda, tipo, status, contraparte) VALUES "
              "('t1', 'k1', 'f1', 'prov-1', '2025-12-08', 'x', 'MERCADO BOM', -25050, 25050, 'BRL', 'DEBIT', 'POSTED', 'Bom Ltda')")
    b.commit()
    b.close()
    destino = tmp_path / "agente.db"
    assert banco_do_app.converter(banco_app, destino, banco_pc=pc)["faturas"] == 1   # só a do cartão do app
    a = sqlite3.connect(destino)
    assert a.execute("SELECT fatura_fechada, pagamento_minimo FROM vw_contas WHERE tipo_conta = 'cartao'").fetchone() \
        == (350.0, 50.0)
    assert a.execute("SELECT fatura_id, chave_estavel, contraparte FROM transaction_fact WHERE id = 't1'").fetchone() \
        == ("f1", "prov-1", "Bom Ltda")


def test_arquivo_que_nao_e_o_banco_do_app(tmp_path):
    lixo = tmp_path / "x.db"
    lixo.write_bytes(b"nao e sqlite")
    with pytest.raises(banco_do_app.BancoInvalido):
        banco_do_app.converter(lixo, tmp_path / "y.db")
    outro = tmp_path / "outro.db"
    sqlite3.connect(outro).execute("CREATE TABLE qualquer (a)").connection.close()
    with pytest.raises(banco_do_app.BancoInvalido):
        banco_do_app.converter(outro, tmp_path / "y.db")


def test_ponte_recebe_o_banco_e_aponta_os_agentes_para_ele(banco_app, tmp_path, monkeypatch):
    monkeypatch.delenv("PRISMA_APP_DB", raising=False)
    destino = tmp_path / "app" / "prisma_do_app.db"

    async def perguntar(*_):
        return {"resposta": "ok", "rota": "agentes"}

    c = TestClient(criar_app(perguntar=perguntar, tokens=[TOKEN], banco_do_app=destino, banco_pc=tmp_path / "nao-existe.db"))
    assert c.post("/v1/dados", content=banco_app.read_bytes()).status_code == 401
    r = c.post("/v1/dados", content=banco_app.read_bytes(), headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200 and r.json()["transacoes"] == 3
    import os
    assert os.environ["PRISMA_APP_DB"] == str(destino)
    assert not (tmp_path / "app" / "recebido_do_app.db").exists()     # o original do celular não fica guardado
    ruim = c.post("/v1/dados", content=b"lixo", headers={"Authorization": f"Bearer {TOKEN}"})
    assert ruim.status_code == 422
