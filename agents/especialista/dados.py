"""Dados da pessoa, lidos do banco da Pluggy (o mesmo do PrismaAPP), somente leitura.

O banco é gerado pelo agente-sql (./prisma.sh pluggy) e tem a view vw_registers, a mesma que as telas
do app usam: valor_gasto já exclui transferências (fatura, mesma titularidade, investimentos) e
desconta estornos; valor_entrada só conta entradas em conta. As contas são feitas em SQL/Python,
nunca pelo Gemini.
"""

import sqlite3
from datetime import date, timedelta

from comum.cliente_mcp import conectar
from comum.config import BANCO_APP


class SemDados(RuntimeError):
    pass


def _conectar() -> sqlite3.Connection:
    if not BANCO_APP.exists():
        raise SemDados(f"Banco da Pluggy não encontrado em {BANCO_APP}. Rode ./prisma.sh pluggy.")
    con = sqlite3.connect(f"file:{BANCO_APP}?mode=ro", uri=True)
    con.execute("PRAGMA query_only = 1")
    return con


MIN_LANCAMENTOS_NO_MES = 5      # abaixo disso, o mês atual ainda diz pouco e o resumo usa o último mês com dados


def _ultimo_mes_com_dados(con, hoje: str) -> str | None:
    r = con.execute("SELECT substr(MAX(data), 1, 7) FROM vw_registers WHERE data <= ? AND (valor_gasto > 0 "
                    "OR valor_entrada > 0) AND substr(data, 1, 7) < ?", (hoje, hoje[:7])).fetchone()
    return r[0] if r else None


def resumo(periodo: str | None = None, hoje: date | None = None) -> dict:
    """Resumo dos dados da pessoa para o Especialista, todo calculado em SQL/Python:

    - o mês (AAAA-MM): entradas, gastos, saldo do mês e maiores categorias. Sem período, usa o mês atual;
      se ele ainda tem poucos lançamentos (ex.: dia 1º), usa o último mês com dados e diz isso;
    - os últimos 90 dias: onde a pessoa mais gasta (categorias e estabelecimentos, com média por mês),
      gastos que se repetem todo mês (assinaturas, mensalidades), juros e tarifas pagos e as parcelas futuras;
    - as contas: saldo, fatura atual, limite e quanto do limite do cartão está em uso.
    Parcelas futuras não entram nos gastos do mês nem dos 90 dias."""
    hoje_d = hoje or date.today()
    hoje = hoje_d.isoformat()
    inicio_90 = (hoje_d - timedelta(days=90)).isoformat()
    inicio_120 = (hoje_d - timedelta(days=120)).isoformat()
    observacao = None
    with _conectar() as con:
        meses = [r[0] for r in con.execute(
            "SELECT DISTINCT substr(data, 1, 7) FROM vw_registers WHERE data <= ? ORDER BY 1", (hoje,))]
        if not meses:
            raise SemDados("O banco da Pluggy não tem transações.")
        if periodo is None:
            periodo = hoje[:7]
            n = con.execute("SELECT COUNT(*) FROM vw_registers WHERE substr(data, 1, 7) = ? AND data <= ? AND "
                            "(valor_gasto > 0 OR valor_entrada > 0)", (periodo, hoje)).fetchone()[0]
            anterior = _ultimo_mes_com_dados(con, hoje)
            if n < MIN_LANCAMENTOS_NO_MES and anterior:
                observacao = (f"o mês atual ({periodo}) ainda tem {n} lançamento(s); "
                              f"o resumo do mês usa {anterior}, o último mês com dados")
                periodo = anterior
        filtro = "substr(data, 1, 7) = ? AND data <= ?"
        entradas, gastos = con.execute(
            f"SELECT COALESCE(SUM(valor_entrada), 0), COALESCE(SUM(valor_gasto), 0) FROM vw_registers WHERE {filtro}",
            (periodo, hoje)).fetchone()
        categorias = con.execute(
            f"SELECT categoria, ROUND(SUM(valor_gasto), 2) AS total FROM vw_registers WHERE {filtro} "
            "GROUP BY categoria HAVING total > 0 ORDER BY total DESC LIMIT 8", (periodo, hoje)).fetchall()

        janela = "data > ? AND data <= ? AND valor_gasto > 0"
        gasto_90 = con.execute(f"SELECT COALESCE(SUM(valor_gasto), 0) FROM vw_registers WHERE {janela}",
                               (inicio_90, hoje)).fetchone()[0]
        cat_90 = con.execute(
            f"SELECT categoria, ROUND(SUM(valor_gasto), 2) AS total, COUNT(*) FROM vw_registers WHERE {janela} "
            "GROUP BY categoria ORDER BY total DESC LIMIT 5", (inicio_90, hoje)).fetchall()
        est_90 = con.execute(
            f"SELECT COALESCE(NULLIF(trim(estabelecimento), ''), trim(descricao)) AS onde, ROUND(SUM(valor_gasto), 2) "
            f"AS total, COUNT(*) FROM vw_registers WHERE {janela} GROUP BY onde ORDER BY total DESC LIMIT 5",
            (inicio_90, hoje)).fetchall()
        recorrentes = con.execute(
            "SELECT COALESCE(NULLIF(trim(estabelecimento), ''), trim(descricao)) AS onde, "
            "COUNT(DISTINCT substr(data, 1, 7)) AS meses, "
            "ROUND(SUM(valor_gasto) / COUNT(DISTINCT substr(data, 1, 7)), 2) AS por_mes, COUNT(*), categoria "
            "FROM vw_registers WHERE data > ? AND data <= ? AND valor_gasto > 0 AND COALESCE(total_parcelas, 0) <= 1 "
            "GROUP BY onde HAVING meses >= 3 ORDER BY por_mes DESC LIMIT 8", (inicio_120, hoje)).fetchall()
        # crédito caro e tarifas: o gasto mais fácil de evitar (juros do cheque especial, rotativo, IOF, tarifas)
        juros = con.execute(
            f"SELECT COALESCE(NULLIF(trim(categoria), ''), trim(descricao)), ROUND(SUM(valor_gasto), 2), COUNT(*) "
            f"FROM vw_registers WHERE {janela} AND (lower(categoria) LIKE '%juros%' OR lower(categoria) LIKE '%tarifa%' "
            "OR lower(categoria) LIKE '%encargo%' OR upper(descricao) LIKE '%JUROS%' OR upper(descricao) LIKE '%IOF%' "
            "OR upper(descricao) LIKE '%ENCARGO%' OR upper(descricao) LIKE '%TARIFA%' OR upper(descricao) LIKE '%MULTA%') "
            "GROUP BY 1 ORDER BY 2 DESC", (inicio_90, hoje)).fetchall()
        futuras = con.execute("SELECT COALESCE(SUM(valor_gasto), 0), COUNT(*) FROM vw_registers "
                              "WHERE data > ? AND valor_gasto > 0", (hoje,)).fetchone()
        try:                                              # banco do agente-sql (colunas em português)
            contas = con.execute(
                "SELECT conta, CASE tipo_conta WHEN 'cartao' THEN 'CREDIT' ELSE 'BANK' END, "
                "ROUND(COALESCE(saldo, fatura_fechada), 2), ROUND(limite_total, 2), ROUND(limite_disponivel, 2) "
                "FROM vw_contas").fetchall()
        except sqlite3.OperationalError:
            try:                                          # banco copiado do celular (tabelas do app)
                contas = con.execute(
                    "SELECT trim(name), type, ROUND(balanceCents / 100.0, 2), ROUND(creditLimitCents / 100.0, 2), "
                    "ROUND(availableLimitCents / 100.0, 2) FROM account_dim").fetchall()
            except sqlite3.OperationalError:              # sem tabela de contas
                contas = []

    def conta(nome, tipo, saldo, limite, disponivel):
        c = {"conta": nome, "tipo": "cartão" if tipo == "CREDIT" else "conta", "saldo_ou_fatura": saldo}
        if tipo == "CREDIT":
            c["limite_total"], c["limite_disponivel"] = limite, disponivel
            if limite:
                c["uso_do_limite_pct"] = round(100 * (limite - (disponivel or 0)) / limite, 1)
        return c

    return {
        "periodo": periodo,
        **({"observacao": observacao} if observacao else {}),
        "meses_com_dados": meses,
        "entradas": round(entradas, 2),
        "gastos": round(gastos, 2),
        "saldo_do_mes": round(entradas - gastos, 2),
        "maiores_gastos_por_categoria": [{"categoria": c, "total": t} for c, t in categorias],
        "ultimos_90_dias": {
            "de": inicio_90, "ate": hoje,
            "gasto_total": round(gasto_90, 2),
            "media_por_mes": round(gasto_90 / 3, 2),
            "onde_mais_gasta": [{"categoria": c, "total": t, "media_por_mes": round(t / 3, 2), "compras": n}
                                for c, t, n in cat_90],
            "estabelecimentos": [{"onde": o, "total": t, "compras": n} for o, t, n in est_90],
        },
        "gastos_recorrentes": [{"onde": o, "meses": m, "media_por_mes": v, "compras": n, "categoria": c}
                               for o, m, v, n, c in recorrentes],
        "juros_e_tarifas_90_dias": {"total": round(sum(t for _, t, _ in juros), 2),
                                    "itens": [{"o_que": o, "total": t, "vezes": n} for o, t, n in juros]},
        "parcelas_futuras": {"total": round(futuras[0], 2), "quantidade": futuras[1]},
        "contas": [conta(*c) for c in contas],
    }


async def indicadores() -> list[str]:
    """Taxas oficiais do Banco Central, pedidas ao Agente de Indicadores por MCP. Vazio se não der."""
    try:
        async with conectar("indicadores") as cliente:
            return (await cliente.chamar("juros_do_credito", {})).get("resumo", [])
    except Exception:
        return []
