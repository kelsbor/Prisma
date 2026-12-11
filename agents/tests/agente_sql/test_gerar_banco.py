"""Testes da carga (gerar_banco.py) com uma Pluggy simulada. Sem internet."""

import sqlite3
import sys
import tempfile
import unittest
import urllib.parse
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agente_sql"))

import agente  # noqa: E402
import gerar_banco  # noqa: E402

HOJE = date.today()
PASSADO = (HOJE - timedelta(days=40)).replace(day=15)
FUTURO = (HOJE + timedelta(days=40)).replace(day=15)

CATEGORIAS = [
    {"id": "11000000", "description": "Food", "descriptionTranslated": "Alimentação"},
    {"id": "11020000", "description": "Food delivery", "descriptionTranslated": "Delivery de alimentos",
     "parentId": "11000000"},
    {"id": "11020100", "description": "Pizza", "descriptionTranslated": "Pizzaria"},   # sem parentId: deduz
    {"id": "05100000", "description": "Credit card payment", "descriptionTranslated": "Pagamento de cartão"},
]
CONTAS = [
    {"id": "c1", "type": "BANK", "subtype": "CHECKING_ACCOUNT", "name": "Banco X - Conta", "balance": 1500.25,
     "bankData": {"overdraftContractedLimit": 1000, "overdraftUsedLimit": 0}},
    {"id": "k1", "type": "CREDIT", "subtype": "CREDIT_CARD", "name": "Cartão Platinum ", "balance": 820.0,
     "creditData": {"creditLimit": 5000, "availableCreditLimit": 4180, "balanceDueDate": "2026-12-10T00:00:00Z",
                    "balanceCloseDate": "2026-12-03", "minimumPayment": 120.5, "brand": "VISA"}},
]
FATURAS = [{"id": "f1", "dueDate": "2026-10-10", "billClosingDate": "2026-10-03", "totalAmount": 1234.56,
            "minimumPaymentAmount": 200, "financeCharges": [{"type": "IOF", "amount": 3.1},
                                                             {"type": "LATE_PAYMENT_FEE", "amount": 10},
                                                             {"type": "OTHER", "amount": 99}]}]


def transacoes():
    return {
        "c1": [
            {"id": "t1", "date": "2026-10-05T12:00:00Z", "description": "SALARIO", "amount": 4500, "type": "CREDIT"},
            {"id": "t2", "date": "2026-10-10T12:00:00Z", "description": "PAGAMENTO FATURA", "amount": -800,
             "type": "DEBIT", "categoryId": "05100000"},
            {"id": "t3", "date": "2026-10-11T02:00:00Z", "description": "PIX ENVIADO", "amount": -50, "type": "DEBIT",
             "providerId": "prov-3", "paymentData": {"paymentMethod": "PIX", "receiver": {"name": "Maria Silva"},
                                                     "payer": {"name": "Eu"}}},
        ],
        "k1": [
            # duas compras iguais no mesmo dia: cada uma precisa da sua chave estável
            {"id": "t4", "date": "2026-10-12T15:00:00Z", "description": "IFOOD", "amount": 48.7, "type": "DEBIT",
             "categoryId": "11020100", "merchant": {"name": "iFood"}},
            {"id": "t5", "date": "2026-10-12T15:00:00Z", "description": "IFOOD", "amount": 48.7, "type": "DEBIT",
             "categoryId": "11020100", "merchant": {"name": "iFood"}},
            {"id": "t6", "date": "2026-10-15T12:00:00Z", "description": "Pagamento recebido", "amount": -800,
             "type": "CREDIT", "operationType": "PAGAMENTO_FATURA"},
            {"id": "t7", "date": f"{PASSADO}T12:00:00Z", "description": "LOJA 1/3", "amount": 100, "type": "DEBIT",
             "merchant": {"name": "Loja"}, "creditCardMetadata": {
                 "installmentNumber": 1, "totalInstallments": 3, "purchaseDate": f"{PASSADO}", "billId": "f1"}},
            {"id": "t8", "date": f"{FUTURO}T12:00:00Z", "description": "Loja 3/3", "amount": 100, "type": "DEBIT",
             "status": "PENDING", "creditCardMetadata": {
                 "installmentNumber": 3, "totalInstallments": 3, "purchaseDate": f"{PASSADO}",
                 "billId": "nao-existe"}},
        ],
    }


class PluggyFalsa:
    def __init__(self):
        self.transacoes = transacoes()
        self.com_faturas = True

    def __call__(self, metodo, caminho, api_key=None, corpo=None):
        params = urllib.parse.parse_qs(caminho.split("?", 1)[1]) if "?" in caminho else {}
        if caminho == "/auth":
            return {"apiKey": "k"}
        if caminho.startswith("/categories"):
            return {"results": CATEGORIAS, "totalPages": 1}
        if caminho.startswith("/items/"):
            return {"id": "item1", "connector": {"name": "MeuPluggy", "isOpenFinance": True}, "status": "UPDATED"}
        if caminho.startswith("/accounts"):
            return {"results": CONTAS}
        if caminho.startswith("/bills"):
            if not self.com_faturas:
                raise SystemExit("Erro 400 da Pluggy em /bills")
            return {"results": FATURAS if params["accountId"][0] == "k1" else [], "totalPages": 1}
        if caminho.startswith("/v2/transactions"):
            return {"results": self.transacoes[params["accountId"][0]], "next": None}
        raise AssertionError(caminho)


class GerarBancoTest(unittest.TestCase):
    def setUp(self):
        self._pasta = tempfile.TemporaryDirectory()
        self.pasta = Path(self._pasta.name)
        self.pluggy = PluggyFalsa()
        self._patches = [
            patch.object(gerar_banco, "chamar", self.pluggy),
            patch.dict(gerar_banco.CONFIG, {"banco": str(self.pasta / "prisma.db"), "pluggy_client_id": "id",
                                            "pluggy_client_secret": "s", "pluggy_item_ids": ["item1"]}),
            patch.object(agente, "PASTA", self.pasta),
            patch.dict(agente.CONFIG, {"banco": "prisma.db"}),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._pasta.cleanup()

    def carregar(self):
        with patch("builtins.print"):
            gerar_banco.main()

    def sql(self, consulta):
        return agente.executar_sql(consulta)["linhas"]

    def test_vw_registers_aplica_as_regras(self):
        self.carregar()
        linhas = {r[0]: tuple(r[1:]) for r in self.sql(
            "SELECT transacao_id, tipo, valor_gasto, valor_entrada, categoria, grupo_categoria, forma_pagamento, "
            "contraparte, data FROM vw_registers")}
        self.assertEqual(linhas["t1"][:3], ("entrada", 0, 4500.0))
        self.assertEqual(linhas["t2"][:2], ("transferencia", 0))                  # categoria de pagamento de cartão
        self.assertEqual(linhas["t6"][:2], ("transferencia", 0))                  # operationType PAGAMENTO_FATURA
        self.assertEqual(linhas["t4"][:5], ("gasto", 48.7, 0, "Pizzaria", "Alimentação"))   # grupo de nível 3
        self.assertEqual(linhas["t3"][5:], ("pix", "Maria Silva", "2026-10-10"))  # 02:00 UTC = dia 10 em Brasília
        self.assertEqual(linhas["t4"][5], "cartao")
        self.assertEqual(self.sql("SELECT ROUND(SUM(valor_gasto), 2) FROM vw_registers WHERE data <= '2026-10-31' AND parcela IS NULL"),
                         [[147.4]])

    def test_vw_contas_e_vw_faturas(self):
        self.carregar()
        # O balance do cartão (820) não é fatura: a fechada vem da bill_fact (f1) e a aberta soma as compras
        # sem fatura desde o fechamento, sem o pagamento da fatura (t6), a parcela da f1 (t7) e a futura (t8).
        self.assertEqual(self.sql("SELECT conta, banco, tipo_conta, saldo, fatura_fechada, fechamento_fatura_fechada, "
                                  "vencimento_fatura_fechada, pagamento_minimo, fatura_aberta, proximo_fechamento, "
                                  "limite_total, limite_disponivel, limite_usado FROM vw_contas ORDER BY tipo_conta"),
                         [["Cartão Platinum", "Banco X", "cartao", None, 1234.56, "2026-10-03", "2026-10-10", 120.5,
                           97.4, "2026-11-03", 5000.0, 4180.0, 820.0],
                          ["Banco X - Conta", "Banco X", "conta", 1500.25, None, None, None, None, None, None,
                           None, None, None]])
        self.assertEqual(self.sql("SELECT cartao, mes_referencia, valor_total, pagamento_minimo, encargos, valor_pago, "
                                  "situacao FROM vw_faturas"),
                         [["Cartão Platinum", "2026-10", 1234.56, 200.0, 13.1, 800.0, "paga em parte"]])  # OTHER fica de fora
        self.assertEqual(self.sql("SELECT valor_pago_fatura_fechada, situacao_fatura_fechada FROM vw_contas "
                                  "WHERE tipo_conta = 'cartao'"), [[800.0, "paga em parte"]])   # t6 pagou 800

    def test_situacao_da_fatura(self):
        self.carregar()
        with closing(sqlite3.connect(self.pasta / "prisma.db")) as con:
            con.execute("UPDATE transaction_fact SET valor_centavos = 123456 WHERE id = 't6'")    # pagou tudo
            con.commit()
        self.assertEqual(self.sql("SELECT situacao FROM vw_faturas"), [["paga"]])
        with closing(sqlite3.connect(self.pasta / "prisma.db")) as con:
            con.execute("DELETE FROM transaction_fact WHERE id = 't6'")                             # sem pagamento
            con.commit()
        self.assertEqual(self.sql("SELECT situacao FROM vw_faturas"), [["vencida sem pagamento"]])  # venceu em 10/10

    def test_vw_parcelamentos_junta_as_parcelas(self):
        self.carregar()
        self.assertEqual(self.sql("SELECT cartao, estabelecimento, data_compra, total_parcelas, parcelas_lancadas, "
                                  "parcelas_restantes, valor_parcela, valor_total, valor_restante FROM vw_parcelamentos"),
                         [["Cartão Platinum", "Loja", PASSADO.isoformat(), 3, 1, 2, 100.0, 300.0, 200.0]])

    def test_chaves_e_fatura_inexistente(self):
        self.carregar()
        with closing(sqlite3.connect(self.pasta / "prisma.db")) as con:
            chaves = dict(con.execute("SELECT id, chave_estavel FROM transaction_fact"))
            faturas = dict(con.execute("SELECT id, fatura_id FROM transaction_fact WHERE id IN ('t7', 't8')"))
        self.assertEqual(len(set(chaves.values())), len(chaves))                 # t4 e t5 não colidem
        self.assertEqual(chaves["t3"], "prov-3")                                   # providerId quando existe
        self.assertEqual(faturas, {"t7": "f1", "t8": None})

    def test_recarga_remove_fantasmas_e_mantem_recategorizacao(self):
        self.carregar()
        with closing(sqlite3.connect(self.pasta / "prisma.db")) as con, con:
            chave = con.execute("SELECT chave_estavel FROM transaction_fact WHERE id = 't3'").fetchone()[0]
            con.execute("INSERT INTO category_override VALUES (?, '11000000', '2026-11-01')", (chave,))
        # a Pluggy recriou t3 com outro id e apagou t1
        self.pluggy.transacoes["c1"] = [dict(t, id="t3-novo") if t["id"] == "t3" else t
                                        for t in self.pluggy.transacoes["c1"] if t["id"] != "t1"]
        self.carregar()
        ids = {r[0]: tuple(r[1:]) for r in self.sql("SELECT transacao_id, categoria, categoria_manual FROM vw_registers")}
        self.assertNotIn("t1", ids)
        self.assertNotIn("t3", ids)
        self.assertEqual(ids["t3-novo"], ("Alimentação", 1))

    def test_sem_faturas_a_carga_continua(self):
        self.pluggy.com_faturas = False
        with patch("sys.stderr"):
            self.carregar()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM vw_faturas"), [[0]])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM vw_registers"), [[8]])

    def test_banco_no_formato_antigo_e_recriado(self):
        with closing(sqlite3.connect(self.pasta / "prisma.db")) as con, con:
            con.executescript("CREATE TABLE account_dim (id TEXT PRIMARY KEY, itemId TEXT, balanceCents INTEGER);"
                              "CREATE TABLE category_override (transactionId TEXT PRIMARY KEY, categoryId TEXT);")
        self.carregar()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM vw_contas"), [[2]])

    def test_banco_android_e_recusado_sem_baixar_ou_apagar_dados(self):
        caminho = self.pasta / "prisma.db"
        with closing(sqlite3.connect(caminho)) as con, con:
            con.execute("CREATE TABLE transaction_fact (id TEXT, accountId TEXT, dateEpochDay INTEGER)")
            con.execute("INSERT INTO transaction_fact VALUES ('tx-1', 'account-1', 20000)")
        with patch.object(gerar_banco, "baixar") as baixar:
            with self.assertRaisesRegex(SystemExit, "banco do app Android"):
                gerar_banco.main()
            baixar.assert_not_called()
        with closing(sqlite3.connect(caminho)) as con:
            self.assertEqual(
                con.execute("SELECT id, accountId, dateEpochDay FROM transaction_fact").fetchone(),
                ("tx-1", "account-1", 20000),
            )


class CategoriasTest(unittest.TestCase):
    def test_hierarquia_segue_o_parent_id_da_pluggy(self):
        # padrões reais da árvore da Pluggy
        cats = [
            {"id": "07000000", "description": "Services"},
            {"id": "07010000", "description": "Telecommunications", "parentId": "07000000"},
            {"id": "07010001", "description": "Internet", "parentId": "07010000"},    # 3º nível nos 2 últimos dígitos
            {"id": "20000000", "description": "Insurance"},
            {"id": "200100000", "description": "Life insurance", "parentId": "20000000"},   # código de 9 dígitos
            {"id": "02000000", "description": "Loans"},
            {"id": "02030001", "description": "Mortgage", "parentId": "02000000"},    # pula o nível do meio
            {"id": "99999999", "description": "Others"},                                # sem pai na API
            {"id": "11000000", "description": "Food"},
            {"id": "11020100", "description": "Pizza"},                                 # sem parentId: deduz
            {"id": "11020000", "description": "Delivery", "parentId": "11000000"},
        ]
        linhas = {l[0]: l[1:3] for l in gerar_banco.linhas_categorias(cats)}
        self.assertEqual(linhas["07010001"], ("07010000", 3))
        self.assertEqual(linhas["07010000"], ("07000000", 2))
        self.assertEqual(linhas["200100000"], ("20000000", 2))
        self.assertEqual(linhas["02030001"], ("02000000", 2))
        self.assertEqual(linhas["99999999"], (None, 1))
        self.assertEqual(linhas["11020100"], ("11020000", 3))
        self.assertEqual({n for _, n in linhas.values()}, {1, 2, 3})


if __name__ == "__main__":
    unittest.main()


def test_pix_para_posto_de_combustivel_vira_postos_de_gasolina():
    import gerar_banco as g
    t = {"id": "1", "type": "DEBIT", "amount": -75.23, "date": "2026-12-02T12:00:00Z",
         "description": "PIX ENVIADO   COLUMBUS COMERCIO DE COMB", "categoryId": "10000000", "category": "Groceries"}
    assert g.linha_transacao(t, "c", set())[3] == "19050001"
    assert g.linha_transacao({**t, "id": "2", "description": "Mercado Combo"}, "c", set())[3] == "10000000"
    assert g.linha_transacao({**t, "id": "3", "type": "CREDIT"}, "c", set())[3] == "10000000"   # estorno não muda
