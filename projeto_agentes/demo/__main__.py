"""Dados fictícios para demonstração e testes com usuários (nenhum dado real).

    ./prisma.sh demo            (Windows: .\\prisma.ps1 demo)

Gera ~/.prisma/demo/prisma.db com a pessoa fictícia "Ana": 4 meses de conta e cartão, no mesmo formato da
Pluggy, passando pelo próprio agente-sql/gerar_banco.py (mesmas tabelas e a mesma vw_registers). O perfil foi
montado para os testes: delivery frequente, assinaturas, cartão perto do limite, conta no cheque especial e
uma compra parcelada. As datas acompanham o dia em que o comando roda.

Para usar: PRISMA_APP_DB=~/.prisma/demo/prisma.db no .env (ou na variável de ambiente) e reinicie os agentes.
"""

import importlib
import os
import random
import sys
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

from comum.config import DATA_DIR, RAIZ

DESTINO = DATA_DIR / "demo" / "prisma.db"

CATEGORIAS = [
    ("01000000", "Renda"), ("01010000", "Salário"),
    ("05000000", "Pagamentos"), ("05100000", "Pagamento de cartão"),
    ("08000000", "Compras"), ("08030000", "Supermercado"), ("08040000", "Farmácia"),
    ("11000000", "Alimentação"), ("11010000", "Restaurantes"), ("11020000", "Delivery de alimentos"),
    ("14000000", "Transporte"), ("14020000", "Aplicativos de transporte"),
    ("15000000", "Moradia"), ("15010000", "Aluguel"), ("15020000", "Energia e água"),
    ("17000000", "Assinaturas"), ("17010000", "Streaming"), ("17020000", "Academia"),
    ("18000000", "Tarifas e juros"), ("18010000", "Juros do cheque especial"),
    ("19000000", "Eletrônicos"),
]


def _transacoes(hoje: date) -> tuple[list, list]:
    rnd = random.Random(42)
    conta, cartao = [], []
    n = 0

    def t(lista, dia: date, desc, valor, tipo, cat, loja=None, parcela=None, status="POSTED"):
        nonlocal n
        n += 1
        item = {"id": f"demo{n}", "date": f"{dia.isoformat()}T12:00:00Z", "description": desc, "amount": valor,
                "type": tipo, "categoryId": cat, "status": status}
        if loja:
            item["merchant"] = {"name": loja}
        if parcela:
            item["creditCardMetadata"] = {"installmentNumber": parcela[0], "totalInstallments": parcela[1]}
        lista.append(item)

    inicio = date(hoje.year, hoje.month, 1)
    meses = []
    for _ in range(4):
        meses.insert(0, inicio)
        inicio = (inicio - timedelta(days=1)).replace(day=1)
    for m in meses:
        def dia(d):
            return min(date(m.year, m.month, 28), date(m.year, m.month, d))
        if dia(5) <= hoje:
            t(conta, dia(5), "SALARIO EMPRESA FICTICIA LTDA", 3200.00, "CREDIT", "01010000")
        if dia(6) <= hoje:
            t(conta, dia(6), "PIX ALUGUEL", -1100.00, "DEBIT", "15010000")
        if dia(10) <= hoje:
            t(conta, dia(10), "CONTA DE LUZ", -round(rnd.uniform(130, 190), 2), "DEBIT", "15020000")
            t(conta, dia(10), "PAGAMENTO FATURA CARTAO", -1500.00, "DEBIT", "05100000")
        if dia(25) <= hoje:
            t(conta, dia(25), "JUROS CHEQUE ESPECIAL", -round(rnd.uniform(12, 28), 2), "DEBIT", "18010000")
        for d, desc, valor, cat, loja in ((3, "NETFLIX.COM", 55.90, "17010000", "Netflix"),
                                          (8, "SPOTIFY", 21.90, "17010000", "Spotify"),
                                          (12, "ACADEMIA FIT", 99.90, "17020000", "Academia Fit")):
            if dia(d) <= hoje:
                t(cartao, dia(d), desc, valor, "DEBIT", cat, loja)
        for k in range(1, 29):
            d = date(m.year, m.month, k)
            if d > hoje:
                break
            if rnd.random() < 0.42:
                t(cartao, d, "IFOOD *PEDIDO", round(rnd.uniform(32, 68), 2), "DEBIT", "11020000", "iFood")
            if rnd.random() < 0.20:
                t(cartao, d, "MERCADO BOM PRECO", round(rnd.uniform(45, 210), 2), "DEBIT", "08030000", "Mercado Bom Preço")
            if rnd.random() < 0.25:
                t(cartao, d, "UBER *VIAGEM", round(rnd.uniform(14, 38), 2), "DEBIT", "14020000", "Uber")
            if rnd.random() < 0.06:
                t(cartao, d, "DROGARIA SAUDE", round(rnd.uniform(18, 90), 2), "DEBIT", "08040000", "Drogaria Saúde")
            if rnd.random() < 0.08:
                t(cartao, d, "RESTAURANTE SABOR", round(rnd.uniform(40, 120), 2), "DEBIT", "11010000", "Restaurante Sabor")
    # celular em 10x: as parcelas futuras ficam com data futura (e aparecem em "parcelas futuras")
    compra = meses[1].replace(day=15)
    for p in range(1, 11):
        quando = (compra.replace(day=1) + timedelta(days=32 * (p - 1))).replace(day=15)
        t(cartao, quando, f"LOJA CELULARES {p}/10", 189.90, "DEBIT", "19000000", "Loja Celulares", (p, 10),
          "POSTED" if quando <= hoje else "PENDING")
    return conta, cartao


def gerar(destino: Path = DESTINO, hoje: date | None = None) -> Path:
    hoje = hoje or date.today()
    conta, cartao = _transacoes(hoje)
    contas = [{"id": "demo-conta", "type": "BANK", "subtype": "CHECKING_ACCOUNT", "name": "Conta Corrente Demo",
               "balance": -126.40},
              {"id": "demo-cartao", "type": "CREDIT", "subtype": "CREDIT_CARD", "name": "Cartão Demo",
               "balance": 1860.35, "creditData": {"creditLimit": 2000, "availableCreditLimit": 139.65,
                                                  "balanceDueDate": f"{hoje + timedelta(days=8)}T00:00:00Z"}}]
    transacoes = {"demo-conta": conta, "demo-cartao": cartao}
    # uma fatura fechada há 2 dias, com as compras do cartão do mês anterior ao fechamento
    fechamento = hoje - timedelta(days=2)
    inicio_fatura = (fechamento.replace(day=1) - timedelta(days=1)).replace(day=min(fechamento.day, 28))
    total_fatura = round(sum(t["amount"] for t in cartao
                             if inicio_fatura.isoformat() <= t["date"][:10] < fechamento.isoformat()), 2)
    faturas = [{"id": "demo-fatura", "billClosingDate": fechamento.isoformat(),
                "dueDate": (hoje + timedelta(days=8)).isoformat(), "totalAmount": total_fatura,
                "minimumPaymentAmount": round(total_fatura * 0.15, 2)}]

    def pluggy_ficticia(metodo, caminho, api_key=None, corpo=None):   # mesma assinatura do chamar() real
        del metodo, api_key, corpo                                       # a Pluggy fictícia só olha o caminho
        if caminho == "/auth":
            return {"apiKey": "demo"}
        if caminho.startswith("/categories"):
            return {"results": [{"id": i, "description": n, "descriptionTranslated": n} for i, n in CATEGORIAS],
                    "totalPages": 1}
        if caminho.startswith("/items/"):
            return {"id": "demo", "connector": {"name": "Banco Demo (fictício)", "imageUrl": ""}, "status": "UPDATED",
                    "lastUpdatedAt": f"{hoje}T08:00:00Z"}
        if caminho.startswith("/accounts"):
            return {"results": contas}
        if caminho.startswith("/v2/transactions"):
            conta_id = urllib.parse.parse_qs(caminho.split("?", 1)[1])["accountId"][0]
            return {"results": transacoes[conta_id], "next": None}
        if caminho.startswith("/bills"):
            return {"results": faturas, "totalPages": 1}
        raise ValueError(caminho)

    pasta_sql = RAIZ.parent / "agente-sql"
    if not (pasta_sql / "gerar_banco.py").exists():
        raise SystemExit(f"Não encontrei o agente-sql em {pasta_sql}.")
    sys.path.insert(0, str(pasta_sql))
    os.environ.setdefault("PRISMA_ENV_FILE", str(destino.parent / "sem.env"))
    gerar_banco = importlib.import_module("gerar_banco")
    gerar_banco.CONFIG.update({"banco": str(destino), "pluggy_client_id": "demo", "pluggy_client_secret": "demo",
                               "pluggy_item_ids": ["demo"]})
    gerar_banco.chamar = pluggy_ficticia
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists():
        destino.unlink()
    gerar_banco.main()
    return destino


def gabarito(destino: Path = DESTINO, hoje: date | None = None) -> str:
    """Respostas certas das tarefas do protocolo de testes com usuários, calculadas no banco gerado."""
    import sqlite3
    hoje = hoje or date.today()
    mes_passado = (hoje.replace(day=1) - timedelta(days=1)).replace(day=1)
    retrasado = (mes_passado - timedelta(days=1)).replace(day=1)

    def brl(v):
        return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    with sqlite3.connect(f"file:{destino}?mode=ro", uri=True) as con:
        def gasto(m):
            return con.execute("SELECT COALESCE(SUM(valor_gasto), 0) FROM vw_registers WHERE substr(data, 1, 7) = ?",
                               (m.strftime("%Y-%m"),)).fetchone()[0]
        inicio = (hoje - timedelta(days=90)).isoformat()
        top = con.execute("SELECT COALESCE(estabelecimento, descricao), SUM(valor_gasto), COUNT(*) FROM vw_registers "
                          "WHERE data > ? AND data <= ? AND valor_gasto > 0 AND categoria NOT IN ('Aluguel') "
                          "GROUP BY 1 ORDER BY 2 DESC LIMIT 3", (inicio, hoje.isoformat())).fetchall()
        juros = con.execute("SELECT COALESCE(SUM(valor_gasto), 0) FROM vw_registers WHERE data > ? AND data <= ? "
                            "AND categoria LIKE 'Juros%'", (inicio, hoje.isoformat())).fetchone()[0]
        fatura, aberta, limite, disp = con.execute("SELECT fatura_fechada, fatura_aberta, limite_total, limite_disponivel "
                                           "FROM vw_contas WHERE tipo_conta = 'cartao'").fetchone()
        saldo = con.execute("SELECT saldo FROM vw_contas WHERE tipo_conta = 'conta'").fetchone()[0]
    return "\n".join([
        f"GABARITO (dados gerados em {hoje.strftime('%d/%m/%Y')}; vale para testes feitos nesse dia)",
        f"T1 gasto em {mes_passado.strftime('%m/%Y')}: {brl(gasto(mes_passado))}",
        f"T2 e no mês anterior ({retrasado.strftime('%m/%Y')}): {brl(gasto(retrasado))}",
        "T3 onde economizar (90 dias, sem o aluguel): " + "; ".join(f"{o} {brl(v)} em {n} compras" for o, v, n in top)
        + f"; juros do cheque especial {brl(juros)}",
        f"T5 cartão: fatura fechada {brl(fatura)}, fatura aberta {brl(aberta or 0)}, limite {brl(limite)}, disponível {brl(disp)}; conta: saldo {brl(saldo)}",
    ])


if __name__ == "__main__":
    caminho = gerar()
    print(f"\nDados fictícios prontos em {caminho}")
    print("\n" + gabarito(caminho) + "\n")
    print("Para usar nos testes: PRISMA_APP_DB=" + str(caminho) + " no .env e reinicie os agentes.")
    print("Para voltar aos seus dados: apague essa linha do .env e reinicie.")
