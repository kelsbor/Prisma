"""Baixa os dados da Pluggy e grava no banco SQLite do agente-sql.

Tabelas (colunas em português, fiéis à API): item_dim, account_dim, bill_fact, transaction_fact,
category_dim e category_override. Views que o agente consulta: vw_registers, vw_contas, vw_faturas
e vw_parcelamentos. Ordem da carga: autenticação, categorias, itens, contas, faturas e transações.

Primeiro tudo é baixado; só depois o banco é gravado, de uma vez. Assim um erro da Pluggy no meio
não deixa o banco pela metade. As tabelas da Pluggy são recriadas a cada carga (some a transação que
a Pluggy recriou com outro id); a category_override, que é do usuário, é mantida.
"""
import hashlib
import json
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from configuracao import carregar

PASTA = Path(__file__).parent
CONFIG = carregar()   # o .env único do projeto (veja configuracao.py)
API = "https://api.pluggy.ai"
BRASILIA = timezone(timedelta(hours=-3))

TABELAS_PLUGGY = ("transaction_fact", "bill_fact", "account_dim", "item_dim", "category_dim")
VIEWS = ("vw_registers", "vw_contas", "vw_faturas", "vw_parcelamentos")
ANDROID_DATABASE_WARNING = (
    "O banco do app Android não pode ser usado como destino da sincronização Pluggy: "
    "o gerador recriaria tabelas e poderia apagar dados. Use a sincronização do Android."
)

TABELAS = """
CREATE TABLE category_dim (
    id TEXT PRIMARY KEY,
    categoria_pai_id TEXT REFERENCES category_dim(id),
    nivel INTEGER NOT NULL,
    nome TEXT NOT NULL,
    nome_original TEXT);
CREATE TABLE item_dim (
    id TEXT PRIMARY KEY,
    nome_conector TEXT, logo_conector TEXT, nome_banco TEXT, open_finance INTEGER, produtos TEXT,
    status TEXT, status_execucao TEXT, codigo_erro TEXT, atualizado_na_pluggy TEXT,
    proxima_sincronizacao TEXT, consentimento_expira_em TEXT, carregado_em TEXT NOT NULL);
CREATE TABLE account_dim (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES item_dim(id),
    tipo TEXT NOT NULL, subtipo TEXT, nome TEXT NOT NULL, numero_mascarado TEXT, moeda TEXT NOT NULL,
    saldo_centavos INTEGER NOT NULL, limite_total_centavos INTEGER, limite_disponivel_centavos INTEGER,
    vencimento_fatura TEXT, fechamento_fatura TEXT, pagamento_minimo_centavos INTEGER, bandeira TEXT,
    nivel_cartao TEXT, tipo_titular TEXT, limite_cheque_especial_centavos INTEGER,
    cheque_especial_usado_centavos INTEGER);
CREATE TABLE bill_fact (
    id TEXT PRIMARY KEY,
    conta_id TEXT NOT NULL REFERENCES account_dim(id),
    data_fechamento TEXT, data_vencimento TEXT, valor_total_centavos INTEGER,
    pagamento_minimo_centavos INTEGER, encargos_centavos INTEGER, moeda TEXT);
CREATE TABLE transaction_fact (
    id TEXT PRIMARY KEY,
    conta_id TEXT NOT NULL REFERENCES account_dim(id),
    fatura_id TEXT REFERENCES bill_fact(id),
    categoria_pluggy_id TEXT REFERENCES category_dim(id),
    chave_estavel TEXT NOT NULL UNIQUE,
    id_provedor TEXT, data TEXT NOT NULL, data_hora TEXT NOT NULL, data_compra TEXT,
    descricao TEXT NOT NULL, descricao_original TEXT, valor_centavos INTEGER NOT NULL,
    valor_api_centavos INTEGER NOT NULL, valor_total_compra_centavos INTEGER, moeda TEXT NOT NULL,
    tipo TEXT NOT NULL, status TEXT NOT NULL, tipo_operacao TEXT, forma_pagamento TEXT, contraparte TEXT,
    categoria_pluggy TEXT, estabelecimento TEXT, cnpj_estabelecimento TEXT, categoria_estabelecimento TEXT,
    codigo_mcc INTEGER, parcela INTEGER, total_parcelas INTEGER, atualizado_em TEXT, json_original TEXT);
CREATE INDEX ix_transaction_conta_data ON transaction_fact (conta_id, data);
CREATE TABLE IF NOT EXISTS category_override (
    chave_transacao TEXT PRIMARY KEY,
    categoria_id TEXT NOT NULL REFERENCES category_dim(id),
    atualizado_em TEXT NOT NULL);
"""

# vw_registers: uma linha por transação, já com conta, banco, categoria final e as regras de gasto.
# Mantém os nomes de coluna da view do app; as quatro últimas colunas são novas.
CORPO_VW_REGISTERS = """
SELECT
    r.id AS transacao_id,
    r.data AS data,
    CAST(substr(r.data, 1, 4) AS INTEGER) AS ano,
    CAST(substr(r.data, 6, 2) AS INTEGER) AS mes,
    r.descricao AS descricao,
    r.estabelecimento AS estabelecimento,
    r.valor_centavos AS valor_centavos,
    r.valor_centavos / 100.0 AS valor,
    r.categoria_id AS categoria_id,
    CASE WHEN COALESCE(r.categoria_id, '') = '' THEN 'Sem categoria'
         ELSE COALESCE(c.nome, r.categoria_pluggy, 'Sem categoria') END AS categoria,
    r.manual AS categoria_manual,
    COALESCE(gp.nome, p.nome, c.nome) AS grupo_categoria,
    CASE WHEN r.transferencia = 1 THEN 'transferencia'
         WHEN r.valor_centavos < 0 THEN 'gasto'
         WHEN r.valor_centavos > 0 AND r.tipo_conta = 'cartao' THEN 'estorno'
         WHEN r.valor_centavos > 0 THEN 'entrada'
         ELSE 'neutro' END AS tipo,
    CASE WHEN r.transferencia = 1 THEN 0
         WHEN r.valor_centavos < 0 OR r.tipo_conta = 'cartao' THEN -r.valor_centavos / 100.0
         ELSE 0 END AS valor_gasto,
    CASE WHEN r.transferencia = 0 AND r.valor_centavos > 0 AND r.tipo_conta = 'conta'
         THEN r.valor_centavos / 100.0 ELSE 0 END AS valor_entrada,
    r.conta AS conta,
    r.tipo_conta AS tipo_conta,
    r.banco AS banco,
    CASE WHEN r.status = 'PENDING' THEN 1 ELSE 0 END AS pendente,
    r.parcela AS parcela,
    r.total_parcelas AS total_parcelas,
    CASE WHEN r.forma_pagamento IS NOT NULL THEN lower(r.forma_pagamento)
         WHEN r.tipo_conta = 'cartao' THEN 'cartao' END AS forma_pagamento,
    r.contraparte AS contraparte,
    r.data_compra AS data_compra,
    CASE WHEN r.data > date('now', 'localtime') THEN 1 ELSE 0 END AS futura,
    -- onde a categoria fica na árvore da Pluggy: 'Serviços > Telecomunicação > Internet'
    CASE WHEN c.id IS NULL THEN 'Sem categoria'
         ELSE COALESCE(gp.nome || ' > ', '') || COALESCE(p.nome || ' > ', '') || c.nome END AS caminho_categoria
FROM (
    SELECT t.*,
        COALESCE(o.categoria_id, t.categoria_pluggy_id) AS categoria_id,
        CASE WHEN o.categoria_id IS NOT NULL THEN 1 ELSE 0 END AS manual,
        CASE WHEN t.tipo_operacao = 'PAGAMENTO_FATURA'
               OR COALESCE(o.categoria_id, t.categoria_pluggy_id, '') = '05100000'
               OR substr(COALESCE(o.categoria_id, t.categoria_pluggy_id, ''), 1, 2) IN ('03', '04')
               -- pagamento da fatura que a Pluggy não marcou: crédito no cartão com cara de pagamento
               OR (o.categoria_id IS NULL AND a.tipo = 'CREDIT' AND t.valor_centavos > 0
                   AND (upper(t.descricao) LIKE 'PAGAMENTO%' OR upper(t.descricao) LIKE 'PAGTO%'
                        OR upper(t.descricao) LIKE 'PGTO%'))
             THEN 1 ELSE 0 END AS transferencia,
        CASE WHEN a.tipo = 'CREDIT' THEN 'cartao' ELSE 'conta' END AS tipo_conta,
        a.nome AS conta,
        COALESCE(i.nome_banco, i.nome_conector) AS banco
    FROM transaction_fact t
    LEFT JOIN account_dim a ON a.id = t.conta_id
    LEFT JOIN item_dim i ON i.id = a.item_id
    LEFT JOIN category_override o ON o.chave_transacao = t.chave_estavel
) r
LEFT JOIN category_dim c ON c.id = r.categoria_id
LEFT JOIN category_dim p ON p.id = c.categoria_pai_id
LEFT JOIN category_dim gp ON gp.id = p.categoria_pai_id
"""

# O balance que a Pluggy manda para cartão não é o valor de nenhuma fatura, então não entra na view.
# fatura_fechada = última fatura já fechada (bill_fact). fatura_aberta = compras ainda sem fatura até o
# próximo fechamento (um mês depois), sem os pagamentos de fatura. Se o cartão liga as compras às faturas,
# uma compra do período da fatura fechada que ficou sem fatura foi para a aberta; senão, conta do fechamento.
# Pagamento de uma fatura (f): crédito de pagamento de fatura no próprio cartão, do dia do fechamento dela até a
# véspera do próximo fechamento (há pagamento feito no próprio dia do fechamento). Com 99% do valor já conta como paga (a Pluggy às vezes difere em centavos).
PAGO_DA_FATURA = """(SELECT COALESCE(SUM(p.valor_centavos), 0) FROM transaction_fact p
      WHERE p.conta_id = f.conta_id AND p.valor_centavos > 0
        AND (p.tipo_operacao = 'PAGAMENTO_FATURA' OR p.categoria_pluggy_id = '05100000')
        AND p.data >= f.data_fechamento AND p.data < date(f.data_fechamento, '+1 month'))"""

SITUACAO_DA_FATURA = f"""CASE
      WHEN f.id IS NULL THEN NULL
      WHEN f.valor_total_centavos <= 0 OR {PAGO_DA_FATURA} >= f.valor_total_centavos * 0.99 THEN 'paga'
      WHEN {PAGO_DA_FATURA} > 0 THEN 'paga em parte'
      WHEN f.data_vencimento < date('now', 'localtime') THEN 'vencida sem pagamento'
      ELSE 'a pagar' END"""

CORPO_VW_CONTAS = f"""
SELECT
    a.nome AS conta,
    COALESCE(i.nome_banco, i.nome_conector) AS banco,
    CASE WHEN a.tipo = 'CREDIT' THEN 'cartao' ELSE 'conta' END AS tipo_conta,
    CASE WHEN a.tipo = 'BANK' THEN a.saldo_centavos / 100.0 END AS saldo,
    f.valor_total_centavos / 100.0 AS fatura_fechada,
    f.data_fechamento AS fechamento_fatura_fechada,
    COALESCE(f.data_vencimento, a.vencimento_fatura) AS vencimento_fatura_fechada,
    a.pagamento_minimo_centavos / 100.0 AS pagamento_minimo,
    CASE WHEN f.id IS NOT NULL THEN {PAGO_DA_FATURA} / 100.0 END AS valor_pago_fatura_fechada,
    {SITUACAO_DA_FATURA} AS situacao_fatura_fechada,
    CASE WHEN f.id IS NOT NULL THEN COALESCE((
      SELECT -SUM(t.valor_centavos) / 100.0 FROM transaction_fact t
      WHERE t.conta_id = a.id AND t.fatura_id IS NULL
        AND t.data < date(f.data_fechamento, '+1 month')
        AND t.data >= CASE WHEN EXISTS (SELECT 1 FROM transaction_fact x WHERE x.fatura_id = f.id)
                           THEN date(f.data_fechamento, '-1 month') ELSE f.data_fechamento END
        AND COALESCE(t.tipo_operacao, '') <> 'PAGAMENTO_FATURA'
        AND COALESCE(t.categoria_pluggy_id, '') <> '05100000'), 0) END AS fatura_aberta,
    date(f.data_fechamento, '+1 month') AS proximo_fechamento,
    a.limite_total_centavos / 100.0 AS limite_total,
    a.limite_disponivel_centavos / 100.0 AS limite_disponivel,
    (a.limite_total_centavos - a.limite_disponivel_centavos) / 100.0 AS limite_usado,
    a.cheque_especial_usado_centavos / 100.0 AS cheque_especial_usado
FROM account_dim a
LEFT JOIN item_dim i ON i.id = a.item_id
LEFT JOIN bill_fact f ON f.id = (
    SELECT b.id FROM bill_fact b
    WHERE b.conta_id = a.id AND b.data_fechamento <= date('now', 'localtime')
    ORDER BY b.data_fechamento DESC LIMIT 1)
"""

CORPO_VW_FATURAS = f"""
SELECT
    a.nome AS cartao,
    COALESCE(i.nome_banco, i.nome_conector) AS banco,
    substr(f.data_vencimento, 1, 7) AS mes_referencia,
    f.data_fechamento AS fechamento,
    f.data_vencimento AS vencimento,
    f.valor_total_centavos / 100.0 AS valor_total,
    f.pagamento_minimo_centavos / 100.0 AS pagamento_minimo,
    COALESCE(f.encargos_centavos, 0) / 100.0 AS encargos,
    {PAGO_DA_FATURA} / 100.0 AS valor_pago,
    {SITUACAO_DA_FATURA} AS situacao
FROM bill_fact f
LEFT JOIN account_dim a ON a.id = f.conta_id
LEFT JOIN item_dim i ON i.id = a.item_id
"""

# Cada parcela é uma linha na Pluggy, sem id do parcelamento: agrupa por cartão, estabelecimento,
# número de parcelas e data da compra (a informada, ou a data da parcela menos parcela - 1 meses).
CORPO_VW_PARCELAMENTOS = """
SELECT
    cartao, estabelecimento, data_compra, total_parcelas,
    total_parcelas - restantes AS parcelas_lancadas,
    restantes AS parcelas_restantes,
    valor_parcela,
    valor_total,
    ROUND(valor_parcela * restantes, 2) AS valor_restante,
    date(data_compra, '+' || (total_parcelas - 1) || ' months') AS ultima_parcela
FROM (
    SELECT
        a.nome AS cartao,
        -- sem estabelecimento, usa a descrição sem o "n/m" do final ("LOJA 2/10" -> "LOJA")
        COALESCE(t.estabelecimento, rtrim(t.descricao, '0123456789/ ')) AS estabelecimento,
        COALESCE(t.data_compra, date(t.data, '-' || (t.parcela - 1) || ' months')) AS data_compra,
        t.total_parcelas AS total_parcelas,
        t.total_parcelas - COALESCE(MAX(CASE WHEN t.data <= date('now', 'localtime') THEN t.parcela END), 0)
            AS restantes,
        ROUND(-AVG(t.valor_centavos) / 100.0, 2) AS valor_parcela,
        ROUND(COALESCE(MAX(t.valor_total_compra_centavos), -AVG(t.valor_centavos) * t.total_parcelas) / 100.0, 2)
            AS valor_total
    FROM transaction_fact t
    JOIN account_dim a ON a.id = t.conta_id AND a.tipo = 'CREDIT'
    WHERE t.total_parcelas > 1 AND t.parcela IS NOT NULL AND t.valor_centavos < 0
    GROUP BY t.conta_id, 2, 3, t.total_parcelas
)
"""

CRIAR_VIEWS = "\n".join(
    f"DROP VIEW IF EXISTS {nome};\nCREATE VIEW {nome} AS{corpo};"
    for nome, corpo in zip(VIEWS, (CORPO_VW_REGISTERS, CORPO_VW_CONTAS, CORPO_VW_FATURAS, CORPO_VW_PARCELAMENTOS))
)


def chamar(metodo, caminho, api_key=None, corpo=None):
    cabecalhos = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        cabecalhos["X-API-KEY"] = api_key
    dados = json.dumps(corpo).encode() if corpo is not None else None
    pedido = urllib.request.Request(API + caminho, data=dados, headers=cabecalhos, method=metodo)
    try:
        with urllib.request.urlopen(pedido, timeout=60) as resposta:
            return json.load(resposta)
    except urllib.error.HTTPError as e:
        sys.exit(f"Erro {e.code} da Pluggy em {caminho}: {e.read().decode(errors='replace')[:300]}")


def centavos(valor):
    return int((Decimal(str(valor)) * 100).quantize(Decimal("1"))) if valor is not None else None


def data_simples(texto):
    """Campos que são só data na Pluggy (vencimento, fechamento, compra): 'AAAA-MM-DD' sem fuso."""
    return texto[:10] if texto else None


def data_brasilia(texto):
    """Data e hora UTC da transação -> data no horário de Brasília (a Pluggy recomenda GMT-3)."""
    dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BRASILIA).date().isoformat()


def pai_deduzido(cat_id, existentes):
    """Pai de uma categoria que veio sem parentId: zera o último par de dígitos diferente de 00 até achar
    um id que exista (07010001 -> 07010000; 11020000 -> 11000000). Sem nenhum, é categoria de nível 1."""
    atual = cat_id
    while True:
        pares = [atual[i:i + 2] for i in range(0, len(atual), 2)]
        ultimo = max((i for i, p in enumerate(pares) if p != "00"), default=0)
        if ultimo == 0:
            return None
        pares[ultimo] = "00"
        atual = "".join(pares)
        if atual in existentes:
            return atual


def linhas_categorias(categorias):
    """A hierarquia vem do parentId da Pluggy, não do formato do código: o 3º nível usa os 2 últimos dígitos
    (07010001 Internet -> 07010000) e há códigos de 9 dígitos (200100000 Seguro de vida -> 20000000).
    O nível é a profundidade na cadeia de pais."""
    existentes = {c["id"] for c in categorias}
    pai = {}
    for c in categorias:
        p = c.get("parentId")
        pai[c["id"]] = p if p in existentes and p != c["id"] else pai_deduzido(c["id"], existentes)

    def nivel(cat_id, visitados=()):
        p = pai.get(cat_id)
        return 1 if not p or p in visitados else 1 + nivel(p, visitados + (cat_id,))

    return [(c["id"], pai[c["id"]], nivel(c["id"]), c.get("descriptionTranslated") or c.get("description") or "",
             c.get("description")) for c in categorias]


def nome_do_banco(conector, contas):
    # No Meu Pluggy o conector é sempre "MeuPluggy": usa o nome da conta bancária até o " - ".
    if conector and conector.lower() != "meupluggy":
        return conector
    banco = next((c for c in contas if c["type"] == "BANK"), None)
    return banco["name"].split(" - ")[0].strip() if banco else None


def todas_as_paginas(api_key, caminho, params):
    """Endpoints paginados por número de página (categorias, faturas)."""
    resultados, pagina, total = [], 1, 1
    while pagina <= total:
        resposta = chamar("GET", f"{caminho}?" + urllib.parse.urlencode({**params, "page": pagina}), api_key)
        resultados += resposta.get("results") or []
        total, pagina = resposta.get("totalPages") or 1, pagina + 1
    return resultados


def todas_as_transacoes(api_key, conta_id):
    transacoes, cursor = [], None
    while True:
        params = {"accountId": conta_id}
        if cursor:
            params["after"] = cursor
        pagina = chamar("GET", "/v2/transactions?" + urllib.parse.urlencode(params), api_key)
        transacoes += pagina["results"]
        proximo = pagina.get("next")
        if not proximo or not pagina["results"]:
            return transacoes
        cursor = urllib.parse.parse_qs(proximo.split("?", 1)[-1]).get("after", [None])[0]


def faturas_do_cartao(api_key, conta_id):
    # /bills só existe para alguns conectores (Open Finance e poucos diretos): sem faturas, segue a carga.
    try:
        return todas_as_paginas(api_key, "/bills", {"accountId": conta_id})
    except (SystemExit, Exception) as e:
        print(f"  (sem faturas para a conta {conta_id}: {e})", file=sys.stderr)
        return []



def linha_item(item, contas, agora):
    conector = item.get("connector") or {}
    return (item["id"], conector.get("name"), conector.get("imageUrl"), nome_do_banco(conector.get("name"), contas),
            int(bool(conector.get("isOpenFinance"))), json.dumps(item.get("products") or []), item.get("status"),
            item.get("executionStatus"), (item.get("error") or {}).get("code"), item.get("lastUpdatedAt"),
            item.get("nextAutoSyncAt"), item.get("consentExpiresAt"), agora)


def linha_conta(conta, item_id):
    credito, banco = conta.get("creditData") or {}, conta.get("bankData") or {}
    return (conta["id"], item_id, conta["type"], conta.get("subtype"),
            (conta.get("marketingName") or conta["name"]).strip(), conta.get("number"),
            conta.get("currencyCode") or "BRL", centavos(conta["balance"]), centavos(credito.get("creditLimit")),
            centavos(credito.get("availableCreditLimit")), data_simples(credito.get("balanceDueDate")),
            data_simples(credito.get("balanceCloseDate")), centavos(credito.get("minimumPayment")),
            credito.get("brand"), credito.get("level"), credito.get("holderType"),
            centavos(banco.get("overdraftContractedLimit")), centavos(banco.get("overdraftUsedLimit")))


def linha_fatura(f, conta_id):
    encargos = [c.get("amount") or 0 for c in f.get("financeCharges") or [] if c.get("type") != "OTHER"]
    return (f["id"], conta_id, data_simples(f.get("billClosingDate")), data_simples(f.get("dueDate")),
            centavos(f.get("totalAmount")), centavos(f.get("minimumPaymentAmount")),
            centavos(sum(encargos)) if encargos else None, f.get("totalAmountCurrencyCode") or "BRL")


# Posto de combustível pago por PIX às vezes vem como Supermercado ("PIX ENVIADO ... COMERCIO DE COMB"). A mesma
# regra existe no PrismaAPP (CategoryFixes.kt), para o app e os agentes mostrarem o mesmo valor por categoria.
POSTO = re.compile(r"\bCOMB(USTIVE(IS|L))?\b|\bAUTO\s*POSTO\b|\bPOSTO\s+DE\s+(GASOLINA|COMBUST)", re.IGNORECASE)
CATEGORIA_POSTO = ("19050001", "Gas stations")


def categoria_corrigida(t, tipo, *textos):
    cat_id, nome = t.get("categoryId"), t.get("category")
    if tipo != "DEBIT" or (cat_id or "").startswith("1905") or not any(x and POSTO.search(x) for x in textos):
        return cat_id, nome
    return CATEGORIA_POSTO


def linha_transacao(t, conta_id, chaves_usadas):
    # Sinal pelo campo type: DEBIT = saída (negativo), CREDIT = entrada (positivo). No cartão o sinal
    # de amount vem invertido, por isso não dá para usar o sinal da API.
    tipo = t["type"].upper()
    valor = abs(centavos(t.get("amountInAccountCurrency") or t["amount"]))
    if tipo == "DEBIT":
        valor = -valor
    data = data_brasilia(t["date"])
    descricao = (t.get("description") or t.get("descriptionRaw") or "Sem descrição").strip()
    loja = t.get("merchant") or {}
    cartao = t.get("creditCardMetadata") or {}
    pagamento = t.get("paymentData") or {}
    contraparte = (pagamento.get("receiver") if tipo == "DEBIT" else pagamento.get("payer")) or {}
    cat_id, cat_nome = categoria_corrigida(t, tipo, descricao, t.get("descriptionRaw"), loja.get("name"),
                                           loja.get("businessName"))
    # chave estável: o providerId do banco, ou um hash de conta + data + valor + descrição. Repetições
    # (duas compras iguais no mesmo dia) ganham #2, #3...
    base = t.get("providerId") or hashlib.sha1(f"{conta_id}|{data}|{valor}|{descricao.upper()}".encode()).hexdigest()
    chave, n = base, 1
    while chave in chaves_usadas:
        n += 1
        chave = f"{base}#{n}"
    chaves_usadas.add(chave)
    return (t["id"], conta_id, cartao.get("billId"), cat_id, chave, t.get("providerId"), data,
            t["date"], data_simples(cartao.get("purchaseDate")), descricao, t.get("descriptionRaw"), valor,
            centavos(t["amount"]), centavos(cartao.get("totalAmount")), t.get("currencyCode") or "BRL", tipo,
            (t.get("status") or "POSTED").upper(), t.get("operationType"), pagamento.get("paymentMethod"),
            contraparte.get("name"), cat_nome, loja.get("name") or loja.get("businessName"),
            loja.get("cnpj"), loja.get("category"), cartao.get("payeeMCC"), cartao.get("installmentNumber"),
            cartao.get("totalInstallments"), t.get("updatedAt"), json.dumps(t, ensure_ascii=False))


def baixar():
    """Baixa tudo da Pluggy e devolve as linhas de cada tabela (nada é gravado aqui)."""
    api_key = chamar("POST", "/auth", corpo={
        "clientId": CONFIG["pluggy_client_id"],
        "clientSecret": CONFIG["pluggy_client_secret"],
    })["apiKey"]
    agora = datetime.now(BRASILIA).isoformat(timespec="seconds")
    linhas = {nome: [] for nome in TABELAS_PLUGGY}
    linhas["category_dim"] = linhas_categorias(todas_as_paginas(api_key, "/categories", {"pageSize": 500}))
    for item_id in CONFIG["pluggy_item_ids"]:
        item = chamar("GET", f"/items/{item_id}", api_key)
        contas = chamar("GET", "/accounts?" + urllib.parse.urlencode({"itemId": item_id, "pageSize": 500}),
                        api_key)["results"]
        linhas["item_dim"].append(linha_item(item, contas, agora))
        for conta in contas:
            linhas["account_dim"].append(linha_conta(conta, item_id))
            if conta["type"] == "CREDIT":
                linhas["bill_fact"] += [linha_fatura(f, conta["id"]) for f in faturas_do_cartao(api_key, conta["id"])]
            transacoes = todas_as_transacoes(api_key, conta["id"])
            chaves = set()
            linhas["transaction_fact"] += [linha_transacao(t, conta["id"], chaves) for t in transacoes]
            print(f"{conta['name']}: {len(transacoes)} transações")
    # fatura_id que não veio no /bills vira nulo (a chave estrangeira não pode apontar para o nada)
    faturas = {f[0] for f in linhas["bill_fact"]}
    linhas["transaction_fact"] = [t if t[2] in faturas or t[2] is None else (t[:2] + (None,) + t[3:])
                                  for t in linhas["transaction_fact"]]
    return linhas


def _usa_schema_android(banco):
    tabela = banco.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'transaction_fact'"
    ).fetchone()
    if not tabela:
        return False
    colunas = {coluna[1] for coluna in banco.execute("PRAGMA table_info(transaction_fact)")}
    return {"accountId", "dateEpochDay"} <= colunas


def preparar_esquema(banco):
    """Recria as tabelas da Pluggy e as views; mantém a category_override do usuário."""
    if _usa_schema_android(banco):
        raise RuntimeError(ANDROID_DATABASE_WARNING)
    for nome in VIEWS:
        banco.execute(f"DROP VIEW IF EXISTS {nome}")
    for nome in TABELAS_PLUGGY:
        banco.execute(f"DROP TABLE IF EXISTS {nome}")
    colunas = [c[1] for c in banco.execute("PRAGMA table_info(category_override)")]
    if colunas and "chave_transacao" not in colunas:      # formato antigo (transactionId): não serve mais
        banco.execute("DROP TABLE category_override")
    banco.executescript(TABELAS)
    banco.executescript(CRIAR_VIEWS)


def gravar(banco, linhas):
    for nome in ("category_dim", "item_dim", "account_dim", "bill_fact", "transaction_fact"):
        if linhas[nome]:
            marcas = ",".join("?" * len(linhas[nome][0]))
            banco.executemany(f"INSERT OR REPLACE INTO {nome} VALUES ({marcas})", linhas[nome])


def main():
    faltando = [k for k in ("pluggy_client_id", "pluggy_client_secret", "pluggy_item_ids") if not CONFIG.get(k)]
    if faltando:
        sys.exit("Faltam as credenciais da Pluggy: preencha PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET e "
                 "PLUGGY_ITEM_IDS no .env do projeto.")
    caminho = (PASTA / CONFIG["banco"]).expanduser()
    if caminho.is_file():
        banco = sqlite3.connect(caminho.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            usa_android = _usa_schema_android(banco)
        finally:
            banco.close()
        if usa_android:
            sys.exit(ANDROID_DATABASE_WARNING)
    linhas = baixar()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    banco = sqlite3.connect(caminho)
    try:
        preparar_esquema(banco)
        gravar(banco, linhas)
        banco.commit()
    finally:
        banco.close()
    print(f"Banco salvo em {caminho}")


if __name__ == "__main__":
    main()
