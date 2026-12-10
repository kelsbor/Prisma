"""Converte o banco do PrismaAPP (Room, enviado pelo celular) no banco do agente-sql.

Assim o chat responde com os MESMOS dados do aplicativo: as conexões, as transações e as categorias escolhidas
à mão no celular. O esquema e as views são os do gerar_banco.py (o agente-sql não muda).

O app não guarda tudo o que o agente usa. O que falta vem do banco do PC (o do `prisma.ps1 pluggy`), quando o
mesmo id existe lá: faturas (bill_fact), a fatura de cada compra, tipo de operação, contraparte, data da compra,
fechamento e pagamento mínimo do cartão e a árvore de categorias (pais). Sem o banco do PC, a conversão funciona,
mas as colunas de fatura ficam vazias.
"""

import os
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BRASILIA = timezone(timedelta(hours=-3))
CABECALHO_SQLITE = b"SQLite format 3\x00"
TABELAS_DO_APP = {"transaction_fact", "account_dim", "item_dim", "category_dim"}


class BancoInvalido(ValueError):
    """O arquivo recebido não é o banco do app."""


def _gerar_banco():
    """Importa o gerar_banco.py do agente-sql (fonte única do esquema e das views)."""
    pasta = Path(os.getenv("PRISMA_SQL_DIR") or Path(__file__).resolve().parents[2] / "agente-sql").resolve()
    if str(pasta) not in sys.path:
        sys.path.insert(0, str(pasta))
    import gerar_banco
    return gerar_banco


def _iso(millis):
    return datetime.fromtimestamp(millis / 1000, BRASILIA).isoformat(timespec="seconds") if millis else None


def _dia(epoch_day):
    return (date(1970, 1, 1) + timedelta(days=int(epoch_day))).isoformat() if epoch_day is not None else None


def _linhas(banco, sql, parametros=()):
    banco.row_factory = sqlite3.Row
    return [dict(r) for r in banco.execute(sql, parametros)]


def _do_pc(banco_pc: Path | None):
    """Tabelas do banco do PC indexadas por id (vazias se ele não existir ou estiver num formato antigo)."""
    vazio = {"categorias": [], "contas": {}, "faturas": [], "transacoes": {}}
    if not banco_pc or not Path(banco_pc).exists():
        return vazio
    try:
        pc = sqlite3.connect(f"file:{Path(banco_pc).as_posix()}?mode=ro", uri=True)
        try:
            return {
                "categorias": _linhas(pc, "SELECT * FROM category_dim"),
                "contas": {r["id"]: r for r in _linhas(pc, "SELECT * FROM account_dim")},
                "faturas": _linhas(pc, "SELECT * FROM bill_fact"),
                "transacoes": {r["id"]: r for r in _linhas(
                    pc, "SELECT id, fatura_id, chave_estavel, id_provedor, data_compra, valor_total_compra_centavos, "
                        "tipo_operacao, forma_pagamento, contraparte, cnpj_estabelecimento, categoria_estabelecimento, "
                        "codigo_mcc FROM transaction_fact")},
            }
        finally:
            pc.close()
    except sqlite3.Error:
        return vazio


def validar(arquivo: Path) -> None:
    with open(arquivo, "rb") as f:
        if f.read(16) != CABECALHO_SQLITE:
            raise BancoInvalido("o arquivo não é um banco SQLite")
    app = sqlite3.connect(f"file:{arquivo.as_posix()}?mode=ro", uri=True)
    try:
        tabelas = {r[0] for r in app.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        faltam = TABELAS_DO_APP - tabelas
        colunas = {r[1] for r in app.execute("PRAGMA table_info(transaction_fact)")}
    except sqlite3.DatabaseError as e:
        raise BancoInvalido(f"banco ilegível: {e}") from None
    finally:
        app.close()
    if faltam or "accountId" not in colunas:
        raise BancoInvalido("não é o banco do PrismaAPP (faltam " + ", ".join(sorted(faltam) or ["colunas"]) + ")")


def converter(origem: Path, destino: Path, banco_pc: Path | None = None) -> dict:
    """Gera `destino` (banco do agente-sql) a partir de `origem` (banco do app). Troca o arquivo de uma vez."""
    validar(origem)
    gb = _gerar_banco()
    pc = _do_pc(banco_pc)
    agora = datetime.now(BRASILIA).isoformat(timespec="seconds")

    app = sqlite3.connect(f"file:{Path(origem).as_posix()}?mode=ro", uri=True)
    try:
        itens = _linhas(app, "SELECT * FROM item_dim")
        contas = _linhas(app, "SELECT * FROM account_dim")
        transacoes = _linhas(app, "SELECT * FROM transaction_fact")
        categorias_app = _linhas(app, "SELECT * FROM category_dim")
        tem_override = app.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'category_override'").fetchone()
        overrides = _linhas(app, "SELECT * FROM category_override") if tem_override else []
    finally:
        app.close()

    # Categorias: a árvore do PC (tem o parentId da Pluggy); as que só o app tem têm o pai deduzido pelo código.
    categorias = {c["id"]: (c["id"], c["categoria_pai_id"], c["nivel"], c["nome"], c["nome_original"])
                  for c in pc["categorias"]}
    faltando = [{"id": c["id"], "descriptionTranslated": c["name"], "description": c.get("originalName")}
                for c in categorias_app if c["id"] not in categorias]
    if faltando:
        todas = [{"id": i, "parentId": p, "descriptionTranslated": n, "description": o}
                 for i, p, _, n, o in categorias.values()] + faltando
        for linha in gb.linhas_categorias(todas):
            categorias.setdefault(linha[0], linha)

    linhas_itens = [(i["id"], i.get("connectorName"), i.get("connectorImageUrl"), i.get("bankName"), None, None,
                     i.get("status"), i.get("executionStatus"), i.get("errorCode"), _iso(i.get("lastUpdatedAt")),
                     _iso(i.get("nextAutoSyncAt")), _iso(i.get("consentExpiresAt")), agora) for i in itens]

    linhas_contas = []
    for a in contas:
        p = pc["contas"].get(a["id"], {})
        linhas_contas.append((
            a["id"], a["itemId"], a["type"], a.get("subtype"), a["name"], a.get("numberMasked"),
            a.get("currencyCode") or "BRL", a["balanceCents"], a.get("creditLimitCents"), a.get("availableLimitCents"),
            _dia(a.get("balanceDueDateEpochDay")) or p.get("vencimento_fatura"), p.get("fechamento_fatura"),
            p.get("pagamento_minimo_centavos"), p.get("bandeira"), p.get("nivel_cartao"), p.get("tipo_titular"),
            p.get("limite_cheque_especial_centavos"), p.get("cheque_especial_usado_centavos")))

    ids_contas = {a["id"] for a in contas}
    linhas_faturas = [(f["id"], f["conta_id"], f["data_fechamento"], f["data_vencimento"], f["valor_total_centavos"],
                       f["pagamento_minimo_centavos"], f["encargos_centavos"], f["moeda"])
                      for f in pc["faturas"] if f["conta_id"] in ids_contas]
    ids_faturas = {f[0] for f in linhas_faturas}

    linhas_transacoes, chaves, chave_de = [], set(), {}
    for t in transacoes:
        p = pc["transacoes"].get(t["id"], {})
        chave = p.get("chave_estavel") or t["id"]
        if chave in chaves:
            chave = t["id"]
        chaves.add(chave)
        chave_de[t["id"]] = chave
        fatura = p.get("fatura_id") if p.get("fatura_id") in ids_faturas else None
        linhas_transacoes.append((
            t["id"], t["accountId"], fatura, t.get("pluggyCategoryId"), chave, p.get("id_provedor"),
            _dia(t["dateEpochDay"]), _iso(t.get("dateTimeMillis")) or _dia(t["dateEpochDay"]), p.get("data_compra"),
            t.get("description") or "Sem descrição", t.get("descriptionRaw"), t["amountCents"], t["rawAmountCents"],
            p.get("valor_total_compra_centavos"), t.get("currencyCode") or "BRL", (t.get("type") or "").upper(),
            (t.get("status") or "POSTED").upper(), p.get("tipo_operacao"), p.get("forma_pagamento"),
            p.get("contraparte"), t.get("pluggyCategory"), t.get("merchantName"), p.get("cnpj_estabelecimento"),
            p.get("categoria_estabelecimento"), p.get("codigo_mcc"), t.get("installmentNumber"),
            t.get("totalInstallments"), _iso(t.get("updatedAtMillis")), None))

    linhas_overrides = [(chave_de[o["transactionId"]], o["categoryId"], _iso(o.get("updatedAtMillis")) or agora)
                        for o in overrides if o["transactionId"] in chave_de]

    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_suffix(".novo")
    temporario.unlink(missing_ok=True)
    novo = sqlite3.connect(temporario)
    try:
        gb.preparar_esquema(novo)
        gb.gravar(novo, {"category_dim": list(categorias.values()), "item_dim": linhas_itens,
                         "account_dim": linhas_contas, "bill_fact": linhas_faturas,
                         "transaction_fact": linhas_transacoes})
        novo.executemany("INSERT OR REPLACE INTO category_override VALUES (?, ?, ?)", linhas_overrides)
        novo.commit()
    finally:
        novo.close()
    _trocar(temporario, destino)
    return {"contas": len(linhas_contas), "transacoes": len(linhas_transacoes), "faturas": len(linhas_faturas),
            "categorias_manuais": len(linhas_overrides), "conexoes": len(linhas_itens)}


def _trocar(novo: Path, destino: Path) -> None:
    """No Windows a troca falha se o agente estiver lendo o arquivo naquele instante: tenta de novo."""
    for tentativa in range(20):
        try:
            os.replace(novo, destino)
            return
        except PermissionError:
            if tentativa == 19:
                raise
            time.sleep(0.25)
