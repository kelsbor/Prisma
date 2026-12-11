"""Testes da proteção do SQL (guardas.py) e do fluxo do agente com ela. Sem internet."""

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agente_sql"))

import agente  # noqa: E402
import guardas  # noqa: E402
from metricas import MetricasExecucao  # noqa: E402

import gerar_banco  # noqa: E402

# Mesmo esquema que o gerar_banco.py cria (tabelas + views), com poucos dados.
ESQUEMA = gerar_banco.TABELAS + gerar_banco.CRIAR_VIEWS + """
CREATE TABLE sync_state (chave TEXT, valor TEXT);
INSERT INTO item_dim (id, nome_banco, carregado_em) VALUES ('i1', 'Banco Teste', '2026-11-25');
INSERT INTO account_dim (id, item_id, tipo, nome, moeda, saldo_centavos) VALUES ('a1', 'i1', 'BANK', 'corrente', 'BRL', 150000);
INSERT INTO category_dim VALUES ('c1', NULL, 1, 'Mercado', NULL);
INSERT INTO transaction_fact (id, conta_id, chave_estavel, data, data_hora, descricao, valor_centavos,
    valor_api_centavos, moeda, tipo, status, categoria_pluggy_id)
VALUES ('t1', 'a1', 'k1', '2026-10-05', '2026-10-05T12:00:00Z', 'Supermercado', -12345, -12345, 'BRL', 'DEBIT', 'POSTED', 'c1'),
       ('t2', 'a1', 'k2', '2026-10-06', '2026-10-06T12:00:00Z', 'Padaria', -1000, -1000, 'BRL', 'DEBIT', 'POSTED', 'c1');
INSERT INTO sync_state VALUES ('token', 'segredo');
"""


class BancoDeTeste(unittest.TestCase):
    def setUp(self):
        self._pasta = tempfile.TemporaryDirectory()
        self.pasta = Path(self._pasta.name)
        with closing(sqlite3.connect(self.pasta / "financas.db")) as con:
            con.executescript(ESQUEMA)
        self._patches = [
            patch.object(agente, "PASTA", self.pasta),
            patch.dict(agente.CONFIG, {"banco": "financas.db"}),
            patch.object(agente, "MetricasExecucao",
                         side_effect=lambda: MetricasExecucao(self.pasta / "metricas.db")),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._pasta.cleanup()

    def resultados_das_metricas(self):
        with closing(sqlite3.connect(self.pasta / "metricas.db")) as con:
            return [r[0] for r in con.execute("SELECT resultado FROM operacoes")]


class ValidacaoSqlTest(BancoDeTeste):
    def assertRecusado(self, sql, trecho=""):
        with self.assertRaises(guardas.SqlRejeitado) as ctx:
            agente.executar_sql(sql)
        self.assertIn(trecho, str(ctx.exception))

    def test_fontes_permitidas_funcionam(self):
        r = agente.executar_sql("SELECT ROUND(SUM(valor_gasto), 2) FROM vw_registers")
        self.assertEqual(r["linhas"], [[133.45]])
        r = agente.executar_sql("SELECT conta, banco, saldo FROM vw_contas")
        self.assertEqual(r["linhas"], [["corrente", "Banco Teste", 1500.0]])
        for view in ("vw_faturas", "vw_parcelamentos"):
            self.assertEqual(agente.executar_sql(f"SELECT COUNT(*) FROM {view}")["linhas"], [[0]])

    def test_cte_e_subconsulta_sobre_a_view_funcionam(self):
        r = agente.executar_sql("WITH x AS (SELECT categoria, valor_gasto FROM vw_registers) "
                                "SELECT categoria, SUM(valor_gasto) FROM x GROUP BY categoria")
        self.assertEqual(r["linhas"], [["Mercado", 133.45]])
        r = agente.executar_sql("SELECT COUNT(*) FROM (SELECT * FROM vw_registers WHERE valor < 0)")
        self.assertEqual(r["linhas"], [[2]])

    def test_tabelas_fora_da_lista_sao_recusadas(self):
        self.assertRecusado("SELECT * FROM sync_state", "sync_state")
        self.assertRecusado("SELECT * FROM transaction_fact", "transaction_fact")
        self.assertRecusado("SELECT * FROM account_dim", "account_dim")
        self.assertRecusado("SELECT * FROM vw_contas JOIN item_dim ON 1", "item_dim")
        self.assertRecusado("SELECT name FROM sqlite_master", "sqlite_master")
        self.assertRecusado("SELECT * FROM vw_registers WHERE conta IN (SELECT valor FROM sync_state)")

    def test_cte_com_nome_de_fonte_e_recusada(self):
        self.assertRecusado("WITH vw_registers AS (SELECT * FROM transaction_fact) SELECT * FROM vw_registers",
                            "CTE")

    def test_escrita_pragma_attach_e_varias_instrucoes_sao_recusadas(self):
        self.assertRecusado("DELETE FROM transaction_fact", "SELECT")
        self.assertRecusado("PRAGMA table_info(account_dim)", "SELECT")
        self.assertRecusado("ATTACH DATABASE 'x.db' AS x", "SELECT")
        self.assertRecusado("SELECT 1; DELETE FROM transaction_fact")
        self.assertRecusado("SELECT * FROM vw_registers; SELECT * FROM sync_state")

    def test_funcoes_perigosas_sao_recusadas(self):
        self.assertRecusado("SELECT load_extension('x')", "load_extension")
        self.assertRecusado("SELECT sqlite_version()", "sqlite_version")

    def test_nada_foi_gravado(self):
        for sql in ("DELETE FROM transaction_fact", "SELECT 1; DELETE FROM transaction_fact"):
            with self.assertRaises(guardas.SqlRejeitado):
                agente.executar_sql(sql)
        with closing(sqlite3.connect(self.pasta / "financas.db")) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM transaction_fact").fetchone()[0], 2)


def chamada(nome, **args):
    """Resposta do Gemini pedindo uma ferramenta."""
    return {"role": "model", "parts": [{"functionCall": {"name": nome, "args": args}}]}


def texto(t):
    return {"role": "model", "parts": [{"text": t}]}


class FluxoComFerramentasTest(BancoDeTeste):
    def rodar(self, pergunta, respostas_do_modelo):
        respostas = iter(respostas_do_modelo)
        self.conversas, self.modos = [], []

        def modelo(sistema, conversa, metricas=None, ferramentas=None, modo="AUTO"):
            self.conversas.append(json.dumps(conversa, ensure_ascii=False))
            self.modos.append(modo)
            return next(respostas)

        with patch.object(agente, "chamar_gemini", side_effect=modelo):
            return agente.responder_detalhado(pergunta, date(2026, 11, 25), log_detalhes=False)

    def test_sql_recusado_ganha_correcao(self):
        r = self.rodar("quanto gastei?", [
            chamada("executar_sql", sql="SELECT * FROM transaction_fact"),
            chamada("executar_sql", sql="SELECT ROUND(SUM(valor_gasto), 2) AS total FROM vw_registers"),
            texto("Você gastou R$ 133,45.")])
        self.assertEqual(r["status"], "sucesso")
        self.assertEqual(r["resposta"], "Você gastou R$ 133,45.")
        self.assertEqual(r["dados"]["linhas"], [[133.45]])
        self.assertEqual(r["passos"], ["executar_sql", "executar_sql"])
        self.assertIn("transaction_fact não pode ser consultada", self.conversas[1])

    def test_muitas_falhas_forcam_o_fim_e_devolvem_erro(self):
        r = self.rodar("quanto gastei?", [chamada("executar_sql", sql="SELECT * FROM sync_state"),
                                          chamada("executar_sql", sql="DELETE FROM account_dim"),
                                          chamada("executar_sql", sql="SELECT * FROM item_dim"),
                                          texto("Não sei.")])
        self.assertEqual(r["status"], "erro_sql")
        self.assertEqual(r["resposta"], agente.MSG_ERRO_SQL)
        self.assertEqual(self.modos, ["AUTO", "AUTO", "AUTO", "NONE"])        # a última rodada não usa ferramenta
        self.assertEqual(self.resultados_das_metricas(), ["erro_sql"])

    def test_valores_vao_ao_modelo_com_dois_centavos(self):
        r = self.rodar("quanto gastei?", [
            chamada("executar_sql", sql="SELECT 1278.2 AS total, 15 AS compras, 'Mercado' AS categoria"),
            texto("Você gastou R$ 1.278,20.")])
        self.assertIn('["1278.20", 15, "Mercado"]', self.conversas[1])       # o modelo recebe o centavo escrito
        self.assertEqual(r["dados"]["linhas"], [[1278.2, 15, "Mercado"]])     # a evidência continua numérica

    def test_descobre_a_categoria_antes_do_sql(self):
        r = self.rodar("quanto gastei no mercado?", [
            chamada("listar_categorias", filtro="mércado"),
            chamada("executar_sql",
                    sql="SELECT ROUND(SUM(valor_gasto), 2) FROM vw_registers WHERE categoria = 'Mercado'"),
            texto("Você gastou R$ 133,45 no mercado.")])
        self.assertEqual(r["status"], "sucesso")
        self.assertEqual(r["passos"], ["listar_categorias", "executar_sql"])
        self.assertIn('"Mercado"', self.conversas[1])                            # o modelo viu o nome exato

    def test_resposta_so_com_listagem(self):
        r = self.rodar("quais bancos eu tenho?", [chamada("listar_bancos"), texto("Você tem conta no Banco Teste.")])
        self.assertEqual(r["status"], "sucesso")
        self.assertEqual(r["dados"]["linhas"], [["Banco Teste", 1, 0]])
        self.assertIsNone(r["sql"])

    def test_resposta_sem_consulta_devolve_erro(self):
        r = self.rodar("quanto gastei?", [texto("Você gastou R$ 1.000,00.")])
        self.assertEqual(r["status"], "erro_sql")


class FerramentasDeDescobertaTest(BancoDeTeste):
    def test_listar_bancos_e_itens(self):
        self.assertEqual(agente.listar_bancos()["linhas"], [["Banco Teste", 1, 0]])
        self.assertEqual(agente.listar_itens()["linhas"],
                         [["corrente", "conta", "Banco Teste", 2, "2026-10-05", "2026-10-06"]])

    def test_listar_categorias_com_filtro_sem_acento(self):
        self.assertEqual(agente.listar_categorias()["linhas"], [["Mercado", 2]])
        self.assertEqual(agente.listar_categorias("MÉRC")["linhas"],
                         [["Mercado", "grupo", "Mercado", "Mercado", 2, "grupo_categoria = 'Mercado'"]])
        self.assertEqual(agente.listar_categorias("farmacia")["linhas"], [])

    def test_categoria_com_irmas_no_grupo_filtra_so_a_categoria(self):
        # o caso que errou na demo: Compras > Supermercado e Compras > Farmácia
        with closing(sqlite3.connect(self.pasta / "financas.db")) as con, con:
            con.executescript("""
                INSERT INTO category_dim VALUES ('08000000', NULL, 1, 'Compras', NULL),
                    ('08030000', '08000000', 2, 'Supermercado', NULL), ('08040000', '08000000', 2, 'Farmácia', NULL),
                    ('07000000', NULL, 1, 'Serviços', NULL), ('07010000', '07000000', 2, 'Telecomunicação', NULL),
                    ('07010001', '07010000', 3, 'Internet', NULL), ('07010002', '07010000', 3, 'Celular', NULL);
                INSERT INTO transaction_fact (id, conta_id, chave_estavel, data, data_hora, descricao, valor_centavos,
                    valor_api_centavos, moeda, tipo, status, categoria_pluggy_id)
                VALUES ('t3', 'a1', 'k3', '2026-11-02', 'x', 'MERCADO', -52026, -52026, 'BRL', 'DEBIT', 'POSTED', '08030000'),
                       ('t4', 'a1', 'k4', '2026-11-03', 'x', 'DROGARIA', -19265, -19265, 'BRL', 'DEBIT', 'POSTED', '08040000'),
                       ('t5', 'a1', 'k5', '2026-11-04', 'x', 'VIVO FIBRA', -9990, -9990, 'BRL', 'DEBIT', 'POSTED', '07010001'),
                       ('t6', 'a1', 'k6', '2026-11-05', 'x', 'CLARO', -4990, -4990, 'BRL', 'DEBIT', 'POSTED', '07010002');
            """)
        mercado = {l[0]: l for l in agente.listar_categorias("supermercado")["linhas"]}
        self.assertEqual(mercado["Supermercado"][1:3], ["categoria", "Compras > Supermercado"])
        filtro = mercado["Supermercado"][5]
        self.assertEqual(filtro, "categoria = 'Supermercado'")
        self.assertEqual(agente.executar_sql(f"SELECT SUM(valor_gasto) FROM vw_registers WHERE {filtro}")["linhas"],
                         [[520.26]])                                              # sem a farmácia
        compras = agente.listar_categorias("compras")["linhas"]
        self.assertEqual(compras[0][1], "grupo")
        self.assertEqual(compras[0][5], "grupo_categoria = 'Compras'")
        telecom = {l[0]: l for l in agente.listar_categorias("telecom")["linhas"]}["Telecomunicação"]
        self.assertEqual(telecom[1], "nivel do meio")
        self.assertEqual(telecom[5], "categoria IN ('Celular', 'Internet')")
        self.assertEqual(agente.executar_sql("SELECT caminho_categoria FROM vw_registers WHERE transacao_id = 't5'")
                         ["linhas"], [["Serviços > Telecomunicação > Internet"]])

    def test_buscar_descricao(self):
        r = agente.buscar_descricao("pádaria")
        self.assertEqual(r["encontradas"], 1)
        self.assertEqual(r["linhas"][0][0], "Padaria")
        self.assertFalse(any("valor" in c for c in r["colunas"]))                # descoberta não devolve R$
        with self.assertRaises(guardas.SqlRejeitado):
            agente.buscar_descricao(" a ")

    def test_ferramenta_desconhecida_e_sql_proibido_viram_erro(self):
        m = MetricasExecucao(self.pasta / "metricas.db")
        self.assertIn("erro", agente.rodar_ferramenta("apagar_tudo", {}, m)[0])
        self.assertIn("erro", agente.rodar_ferramenta("executar_sql", {"sql": "DROP VIEW vw_contas"}, m)[0])


if __name__ == "__main__":
    unittest.main()
