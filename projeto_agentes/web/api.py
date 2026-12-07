"""Local Web API for the Prisma finance interface."""

import asyncio
import calendar
import json
import os
import re
import sqlite3
import statistics
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from comum.config import ARQUIVO_ENV, BANCO_APP, RAIZ

MAX_PAGE_SIZE = 100
MAX_CONNECTIONS = 5
MAX_SYNC_SECONDS = 900
ANDROID_SYNC_DISABLED = (
    "Este banco compartilhado usa o schema Android. A sincronização Pluggy recriaria tabelas "
    "e poderia apagar dados; sincronize no Android e atualize a cópia local."
)
DATABASE = BANCO_APP
APP_AGENT_DIR = RAIZ.parent / "agente-sql"
PLUGGY_API = "https://api.pluggy.ai"
BRAZIL_TIME = ZoneInfo("America/Sao_Paulo")
MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
DIST = Path(__file__).resolve().parent / "dist"
_sync_task: asyncio.Task | None = None
_sync_state: dict[str, Any] = {
    "running": False,
    "succeeded": None,
    "message": "Ainda não foi sincronizado nesta sessão.",
    "started_at": None,
    "finished_at": None,
}
_orchestrator = None

app = FastAPI(title="Prisma Web API", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


def _today() -> date:
    return datetime.now(BRAZIL_TIME).date()


def _cents(value: Any) -> int:
    return int((Decimal(str(value or 0)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _reais(cents: int) -> float:
    return cents / 100


class ChatRequest(BaseModel):
    mensagem: str = Field(min_length=1, max_length=1000)
    conversa_id: str = Field(min_length=1, max_length=100)


class CredentialsRequest(BaseModel):
    client_id: str = Field(min_length=1, max_length=250)
    client_secret: str = Field(min_length=1, max_length=500)
    item_ids: list[str] = Field(min_length=1, max_length=MAX_CONNECTIONS)


class CategoryUpdateRequest(BaseModel):
    category_id: str | None = Field(max_length=100)


def _check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    expected = {
        f"{request.url.scheme}://{request.url.netloc}",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    }
    if origin not in expected:
        raise HTTPException(status_code=403, detail="Origem não autorizada.")


@app.middleware("http")
async def protect_browser_writes(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        try:
            _check_origin(request)
        except HTTPException as error:
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": error.detail}, status_code=error.status_code)
    return await call_next(request)


@contextmanager
def _database():
    if not DATABASE.is_file():
        raise HTTPException(
            status_code=503,
            detail="Banco local não encontrado. Configure a Pluggy e sincronize os dados.",
        )
    uri = DATABASE.as_uri() + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=3)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
    except sqlite3.Error as error:
        raise HTTPException(status_code=503, detail="Não foi possível abrir o banco local.") from error
    try:
        yield connection
    except sqlite3.Error as error:
        raise HTTPException(status_code=503, detail="O banco local não contém os dados esperados.") from error
    finally:
        connection.close()


def _has_object(connection: sqlite3.Connection, name: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?",
        (name,),
    ).fetchone() is not None


def _columns(connection: sqlite3.Connection, name: str) -> set[str]:
    return {row[1] for row in connection.execute(f'PRAGMA table_info("{name}")')}


def _uses_android_schema(connection: sqlite3.Connection) -> bool:
    return (
        _has_object(connection, "transaction_fact")
        and {"accountId", "dateEpochDay"} <= _columns(connection, "transaction_fact")
    )


def _last_sync(connection: sqlite3.Connection) -> str | None:
    if not _has_object(connection, "item_dim"):
        return None
    columns = _columns(connection, "item_dim")
    column = "carregado_em" if "carregado_em" in columns else "lastSyncAt" if "lastSyncAt" in columns else None
    if column is None:
        return None
    row = connection.execute(f'SELECT MAX("{column}") FROM item_dim').fetchone()
    value = row[0] if row else None
    if value is None:
        return None
    if column == "lastSyncAt":
        timestamp = int(value)
        if timestamp <= 0:
            return None
        seconds = timestamp / 1000 if timestamp > 100_000_000_000 else timestamp
        return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat(timespec="seconds")
    return str(value)


def _read_accounts(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    if _has_object(connection, "vw_contas"):
        return [dict(row) for row in connection.execute(
            """SELECT conta, banco, tipo_conta, saldo, fatura_aberta, fatura_fechada,
                      vencimento_fatura_fechada, limite_disponivel, limite_total,
                      pagamento_minimo, situacao_fatura_fechada
               FROM vw_contas ORDER BY tipo_conta, conta"""
        )]
    if not _has_object(connection, "account_dim"):
        return []
    required = {
        "id", "itemId", "type", "name", "balanceCents", "creditLimitCents",
        "availableLimitCents", "balanceDueDateEpochDay",
    }
    if not required <= _columns(connection, "account_dim"):
        raise HTTPException(status_code=503, detail="Schema de contas não suportado pelo painel Web.")
    item_columns = _columns(connection, "item_dim") if _has_object(connection, "item_dim") else set()
    has_item_link = {"id", "bankName"} <= item_columns
    bank_name = "i.bankName" if has_item_link else "NULL"
    item_join = "LEFT JOIN item_dim AS i ON i.id = a.itemId" if has_item_link else ""
    rows = connection.execute(
        f"""SELECT a.type, a.name, {bank_name} AS banco, a.balanceCents,
                   a.creditLimitCents, a.availableLimitCents, a.balanceDueDateEpochDay
            FROM account_dim AS a {item_join}
            ORDER BY CASE WHEN a.type = 'CREDIT' THEN 1 ELSE 0 END, a.name"""
    ).fetchall()
    accounts = []
    for row in rows:
        is_card = row["type"] == "CREDIT"
        due_date = row["balanceDueDateEpochDay"]
        accounts.append({
            "conta": row["name"],
            "banco": row["banco"],
            "tipo_conta": "cartao" if is_card else "conta",
            "saldo": _reais(row["balanceCents"]),
            "fatura_aberta": None,
            "fatura_fechada": None,
            "vencimento_fatura_fechada": (
                (date(1970, 1, 1) + timedelta(days=due_date)).isoformat()
                if is_card and due_date is not None else None
            ),
            "limite_disponivel": (
                _reais(row["availableLimitCents"]) if row["availableLimitCents"] is not None else None
            ),
            "limite_total": _reais(row["creditLimitCents"]) if row["creditLimitCents"] is not None else None,
            "pagamento_minimo": None,
            "situacao_fatura_fechada": None,
        })
    return accounts


def _month_range(month: str) -> tuple[date, date]:
    if not MONTH_PATTERN.fullmatch(month):
        raise HTTPException(status_code=422, detail="Mês inválido; use AAAA-MM.")
    try:
        year, month_number = (int(part) for part in month.split("-"))
        start = date(year, month_number, 1)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Mês inválido; use AAAA-MM.") from error
    return start, date(year, month_number, calendar.monthrange(year, month_number)[1])


def _period_dates(period: str) -> tuple[str | None, str | None]:
    today = _today()
    if period == "month":
        return today.replace(day=1).isoformat(), today.isoformat()
    if period == "last-month":
        last_month = today.replace(day=1) - timedelta(days=1)
        return last_month.replace(day=1).isoformat(), last_month.isoformat()
    if period == "three-months":
        month_index = today.year * 12 + today.month - 1 - 2
        start = date(month_index // 12, month_index % 12 + 1, 1)
        return start.isoformat(), today.isoformat()
    if period == "year":
        return today.replace(month=1, day=1).isoformat(), today.isoformat()
    return None, None


def _transaction(row: sqlite3.Row) -> dict[str, Any]:
    category_id = row["categoria_id"]
    category_manual = bool(row["categoria_manual"])
    return {
        "id": row["transacao_id"],
        "date": row["data"],
        "description": row["descricao"],
        "merchant": row["estabelecimento"],
        "amount": _reais(_cents(row["valor"])),
        "expense": _reais(_cents(row["valor_gasto"])),
        "income": _reais(_cents(row["valor_entrada"])),
        "categoryId": category_id,
        "category": row["categoria"],
        "categoryManual": category_manual,
        "categorySource": "manual" if category_manual else "pluggy" if category_id else "default",
        "account": row["conta"],
        "bank": row["banco"],
        "pending": bool(row["pendente"]),
        "installment": row["parcela"],
        "totalInstallments": row["total_parcelas"],
    }


def _month_transactions(connection: sqlite3.Connection, start: date, end: date) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT transacao_id, data, descricao, estabelecimento, valor, valor_gasto,
                  valor_entrada, categoria_id, categoria, categoria_manual, conta, banco, pendente,
                  parcela, total_parcelas, tipo
           FROM vw_registers WHERE data >= ? AND data <= ? ORDER BY data DESC, transacao_id""",
        (start.isoformat(), end.isoformat()),
    ).fetchall()


def _normalized_key(value: str) -> str:
    plain = unicodedata.normalize("NFD", value)
    plain = "".join(char for char in plain if unicodedata.category(char) != "Mn")
    words = re.sub(r"[^A-Z]+", " ", plain.upper()).strip().split()
    return " ".join([word for word in words if len(word) > 1][:3])


def _search_key(value: str) -> str:
    plain = unicodedata.normalize("NFD", value)
    return "".join(char for char in plain if unicodedata.category(char) != "Mn").lower().strip()


def _recurring(rows: list[sqlite3.Row], reference_month: date) -> list[dict[str, Any]]:
    window_month = reference_month.year * 12 + reference_month.month - 6
    buckets: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        if row["valor"] >= 0 or row["tipo"] == "transferencia" or (row["total_parcelas"] or 1) > 1:
            continue
        row_date = date.fromisoformat(row["data"])
        if row_date.year * 12 + row_date.month - 1 < window_month:
            continue
        key = _normalized_key(row["estabelecimento"] or row["descricao"])
        if len(key) >= 3:
            buckets.setdefault(key, []).append(row)

    recurring = []
    reference_index = reference_month.year * 12 + reference_month.month - 1
    for transactions in buckets.values():
        months = {row["data"][:7] for row in transactions}
        if len(months) < 3 or max(
            int(month[:4]) * 12 + int(month[5:]) - 1 for month in months
        ) < reference_index - 1:
            continue
        amounts = sorted(abs(_cents(row["valor"])) for row in transactions)
        median = amounts[len(amounts) // 2]
        if median <= 0:
            continue
        stable = sum(abs(amount - median) <= median * 0.25 for amount in amounts)
        if stable < len(amounts) * 0.75:
            continue
        latest = max(transactions, key=lambda row: row["data"])
        recurring.append({
            "name": latest["estabelecimento"] or latest["descricao"],
            "amount": _reais(median),
            "monthsCount": len(months),
            "lastDate": latest["data"],
            "category": latest["categoria"],
        })
    return sorted(recurring, key=lambda item: item["amount"], reverse=True)


@app.get("/api/health")
def health() -> dict[str, Any]:
    database_ready = DATABASE.is_file()
    return {
        "status": "ok",
        "database_ready": database_ready,
        "credentials_configured": bool(
            os.getenv("PLUGGY_CLIENT_ID")
            and os.getenv("PLUGGY_CLIENT_SECRET")
            and os.getenv("PLUGGY_ITEM_IDS")
        ),
        "assistant_configured": bool(os.getenv("GOOGLE_API_KEY")),
    }


@app.get("/api/overview")
def overview() -> dict[str, Any]:
    today = _today()
    current_start = today.replace(day=1)
    previous_month_end = current_start - timedelta(days=1)
    previous_start = previous_month_end.replace(day=1)
    previous_end = previous_start.replace(day=min(today.day, previous_month_end.day))
    with _database() as connection:
        accounts = _read_accounts(connection)
        if not _has_object(connection, "vw_registers"):
            raise HTTPException(status_code=503, detail="View financeira não encontrada; sincronize o banco.")
        current = connection.execute(
            """SELECT COALESCE(SUM(CAST(ROUND(valor_gasto * 100) AS INTEGER)), 0)
               FROM vw_registers WHERE data BETWEEN ? AND ?""",
            (current_start.isoformat(), today.isoformat()),
        ).fetchone()[0]
        previous = connection.execute(
            """SELECT COALESCE(SUM(CAST(ROUND(valor_gasto * 100) AS INTEGER)), 0)
               FROM vw_registers WHERE data BETWEEN ? AND ?""",
            (previous_start.isoformat(), previous_end.isoformat()),
        ).fetchone()[0]
        recent = connection.execute(
            """SELECT transacao_id, data, descricao, estabelecimento, valor, valor_gasto,
                      valor_entrada, categoria_id, categoria, categoria_manual, conta, banco, pendente,
                      parcela, total_parcelas
               FROM vw_registers ORDER BY data DESC, transacao_id LIMIT 8"""
        ).fetchall()
        last_sync = _last_sync(connection)
    balances = [account for account in accounts if account["tipo_conta"] == "conta"]
    cards = [account for account in accounts if account["tipo_conta"] == "cartao"]
    card_bills_available = all(
        account["fatura_aberta"] is not None or account["fatura_fechada"] is not None
        for account in cards
    )
    return {
        "today": today.isoformat(),
        "bankBalance": _reais(sum(_cents(account["saldo"]) for account in balances)),
        "cardBills": _reais(sum(
            _cents(account["fatura_aberta"] if account["fatura_aberta"] is not None else account["fatura_fechada"])
            for account in cards
        )) if card_bills_available else None,
        "monthExpense": _reais(current or 0),
        "previousMonthExpense": _reais(previous or 0),
        "accounts": accounts,
        "recentTransactions": [_transaction(row) for row in recent],
        "lastSync": last_sync,
    }


@app.get("/api/transactions")
def transactions(
    query: Annotated[str, Query(max_length=100)] = "",
    period: Annotated[str, Query(pattern="^(all|month|last-month|three-months|year)$")] = "all",
    account: Annotated[str | None, Query(max_length=200)] = None,
    category: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> dict[str, Any]:
    clauses, parameters = [], []
    start, end = _period_dates(period)
    if start:
        clauses.append("data >= ?")
        parameters.append(start)
    if end:
        clauses.append("data <= ?")
        parameters.append(end)
    if query:
        clauses.append(
            "prisma_normalize(COALESCE(descricao, '') || ' ' || COALESCE(estabelecimento, '')) LIKE ? ESCAPE '\\'"
        )
        escaped_query = _search_key(query).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        parameters.append(f"%{escaped_query}%")
    if account:
        clauses.append("conta = ?")
        parameters.append(account)
    if category:
        clauses.append("categoria_id = ?")
        parameters.append(category)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with _database() as connection:
        connection.create_function("prisma_normalize", 1, _search_key, deterministic=True)
        total, expense, income = connection.execute(
            f"""SELECT COUNT(*),
                       COALESCE(SUM(CAST(ROUND(valor_gasto * 100) AS INTEGER)), 0),
                       COALESCE(SUM(CAST(ROUND(valor_entrada * 100) AS INTEGER)), 0) """
            f"FROM vw_registers{where}",
            parameters,
        ).fetchone()
        rows = connection.execute(
            """SELECT transacao_id, data, descricao, estabelecimento, valor, valor_gasto,
                      valor_entrada, categoria_id, categoria, categoria_manual, conta, banco, pendente,
                      parcela, total_parcelas
               FROM vw_registers"""
            + where + " ORDER BY data DESC, transacao_id LIMIT ? OFFSET ?",
            (*parameters, limit, offset),
        ).fetchall()
        accounts = [row[0] for row in connection.execute(
            "SELECT DISTINCT conta FROM vw_registers WHERE conta IS NOT NULL ORDER BY conta"
        )]
        categories = [dict(row) for row in connection.execute(
            """SELECT categoria_id AS id, categoria AS name FROM vw_registers
               WHERE categoria_id IS NOT NULL GROUP BY categoria_id, categoria ORDER BY categoria"""
        )]
    return {
        "items": [_transaction(row) for row in rows],
        "total": total,
        "expense": _reais(expense),
        "income": _reais(income),
        "accounts": accounts,
        "categories": categories,
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/summaries")
def summaries(month: str = Query(default_factory=lambda: _today().strftime("%Y-%m"))) -> dict[str, Any]:
    start, end = _month_range(month)
    selected_month = date(start.year, start.month, 1)
    six_month_start_index = selected_month.year * 12 + selected_month.month - 1 - 5
    evolution_start = date(six_month_start_index // 12, six_month_start_index % 12 + 1, 1)
    with _database() as connection:
        month_rows = _month_transactions(connection, start, end)
        totals = connection.execute(
            """SELECT COALESCE(SUM(CAST(ROUND(valor_gasto * 100) AS INTEGER)), 0),
                      COALESCE(SUM(CAST(ROUND(valor_entrada * 100) AS INTEGER)), 0)
               FROM vw_registers WHERE data BETWEEN ? AND ?""",
            (start.isoformat(), end.isoformat()),
        ).fetchone()
        by_category = connection.execute(
            """SELECT categoria AS name,
                      COALESCE(SUM(CAST(ROUND(valor_gasto * 100) AS INTEGER)), 0) AS amount_cents
               FROM vw_registers WHERE data BETWEEN ? AND ? AND tipo <> 'transferencia'
               GROUP BY categoria HAVING amount_cents > 0 ORDER BY amount_cents DESC""",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        category_total = sum(row["amount_cents"] for row in by_category)
        evolution = connection.execute(
            """SELECT substr(data, 1, 7) AS month,
                      COALESCE(SUM(CAST(ROUND(valor_gasto * 100) AS INTEGER)), 0) AS expense_cents,
                      COALESCE(SUM(CAST(ROUND(valor_entrada * 100) AS INTEGER)), 0) AS income_cents
               FROM vw_registers WHERE data >= ? AND data <= ?
               GROUP BY substr(data, 1, 7)""",
            (evolution_start.isoformat(), end.isoformat()),
        ).fetchall()
        top = connection.execute(
            """SELECT transacao_id, data, descricao, estabelecimento, valor, valor_gasto,
                      valor_entrada, categoria_id, categoria, categoria_manual, conta, banco, pendente,
                      parcela, total_parcelas
               FROM vw_registers WHERE data BETWEEN ? AND ? AND valor < 0
                 AND tipo <> 'transferencia'
               ORDER BY valor ASC LIMIT 5""",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        recurring_rows = connection.execute(
            """SELECT data, descricao, estabelecimento, valor, categoria, tipo, total_parcelas
               FROM vw_registers WHERE data >= ? AND data <= ?""",
            (evolution_start.isoformat(), end.isoformat()),
        ).fetchall()
    evolution_map = {row["month"]: row for row in evolution}
    series = []
    for offset in range(6):
        month_index = six_month_start_index + offset
        key = f"{month_index // 12:04d}-{month_index % 12 + 1:02d}"
        item = evolution_map.get(key)
        series.append({
            "month": key,
            "expense": _reais(item["expense_cents"]) if item else 0,
            "income": _reais(item["income_cents"]) if item else 0,
        })
    return {
        "month": month,
        "expense": _reais(totals[0] or 0),
        "income": _reais(totals[1] or 0),
        "net": _reais((totals[1] or 0) - (totals[0] or 0)),
        "categories": [
            {"name": row["name"], "amount": _reais(row["amount_cents"]),
             "share": row["amount_cents"] / category_total if category_total else 0}
            for row in by_category
        ],
        "evolution": series,
        "topExpenses": [_transaction(row) for row in top],
        "recurring": _recurring(recurring_rows, selected_month),
        "hasTransactions": bool(month_rows),
    }


@app.get("/api/categories")
def categories() -> list[dict[str, Any]]:
    with _database() as connection:
        if not _has_object(connection, "category_dim"):
            raise HTTPException(status_code=503, detail="Catálogo de categorias não encontrado; sincronize o banco.")
        columns = _columns(connection, "category_dim")
        if {"id", "nome", "categoria_pai_id", "nivel"} <= columns:
            return [dict(row) for row in connection.execute(
                """SELECT id, nome AS name, categoria_pai_id AS parentId, nivel AS level
                   FROM category_dim ORDER BY nivel, nome"""
            )]
        if {"id", "name"} <= columns:
            return [dict(row) for row in connection.execute(
                """SELECT id, name, NULL AS parentId, 1 AS level
                   FROM category_dim ORDER BY name"""
            )]
        raise HTTPException(status_code=503, detail="Schema do catálogo de categorias não suportado.")


@app.put("/api/transactions/{transaction_id}/category")
def update_transaction_category(transaction_id: str, request: CategoryUpdateRequest) -> dict[str, str]:
    if not transaction_id or len(transaction_id) > 250:
        raise HTTPException(status_code=422, detail="Identificador de transação inválido.")
    if not DATABASE.is_file():
        raise HTTPException(status_code=503, detail="Banco local não encontrado.")
    connection = None
    try:
        connection = sqlite3.connect(DATABASE, timeout=3)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        if not all(_has_object(connection, name) for name in ("transaction_fact", "category_dim", "category_override")):
            raise HTTPException(status_code=503, detail="O banco não oferece suporte a categorias personalizadas.")
        transaction_columns = _columns(connection, "transaction_fact")
        override_columns = _columns(connection, "category_override")
        if {"id", "chave_estavel"} <= transaction_columns and {
            "chave_transacao", "categoria_id", "atualizado_em"
        } <= override_columns:
            transaction = connection.execute(
                "SELECT chave_estavel FROM transaction_fact WHERE id = ?",
                (transaction_id,),
            ).fetchone()
            override_key = transaction[0] if transaction else None
            override_key_column, category_column, updated_column = (
                "chave_transacao", "categoria_id", "atualizado_em"
            )
            updated_value: str | int = datetime.now(BRAZIL_TIME).isoformat(timespec="seconds")
        elif {"id"} <= transaction_columns and {
            "transactionId", "categoryId", "updatedAtMillis"
        } <= override_columns:
            transaction = connection.execute(
                "SELECT id FROM transaction_fact WHERE id = ?",
                (transaction_id,),
            ).fetchone()
            override_key = transaction[0] if transaction else None
            override_key_column, category_column, updated_column = (
                "transactionId", "categoryId", "updatedAtMillis"
            )
            updated_value = int(datetime.now(timezone.utc).timestamp() * 1000)
        else:
            raise HTTPException(status_code=503, detail="Schema de categorias personalizadas não suportado.")
        if override_key is None:
            raise HTTPException(status_code=404, detail="Transação não encontrada.")
        if request.category_id is None:
            connection.execute(
                f'DELETE FROM category_override WHERE "{override_key_column}" = ?',
                (override_key,),
            )
        else:
            category_exists = connection.execute(
                "SELECT 1 FROM category_dim WHERE id = ?",
                (request.category_id,),
            ).fetchone()
            if category_exists is None:
                raise HTTPException(status_code=422, detail="Categoria não encontrada.")
            connection.execute(
                f'INSERT OR REPLACE INTO category_override ("{override_key_column}", "{category_column}", '
                f'"{updated_column}") VALUES (?, ?, ?)',
                (override_key, request.category_id, updated_value),
            )
        connection.commit()
        return {"message": "Categoria atualizada." if request.category_id else "Categoria automática restaurada."}
    except HTTPException:
        if connection is not None:
            connection.rollback()
        raise
    except sqlite3.Error as error:
        if connection is not None:
            connection.rollback()
        raise HTTPException(status_code=503, detail="Não foi possível atualizar a categoria.") from error
    finally:
        if connection is not None:
            connection.close()


@app.get("/api/settings")
def settings() -> dict[str, Any]:
    credentials_configured = bool(
        os.getenv("PLUGGY_CLIENT_ID")
        and os.getenv("PLUGGY_CLIENT_SECRET")
        and os.getenv("PLUGGY_ITEM_IDS")
    )
    last_sync = None
    connection_count = 0
    sync_supported = True
    if DATABASE.is_file():
        with _database() as connection:
            if _has_object(connection, "item_dim"):
                connection_count = connection.execute("SELECT COUNT(*) FROM item_dim").fetchone()[0]
                last_sync = _last_sync(connection)
            sync_supported = not _uses_android_schema(connection)
    return {
        "credentialsConfigured": credentials_configured,
        "connectionCount": connection_count,
        "databaseReady": DATABASE.is_file(),
        "lastSync": last_sync,
        "syncSupported": sync_supported,
        "syncDisabledReason": None if sync_supported else ANDROID_SYNC_DISABLED,
        "sync": dict(_sync_state),
    }


def _test_credentials(client_id: str, client_secret: str, item_ids: list[str]) -> None:
    payload = json.dumps({"clientId": client_id, "clientSecret": client_secret}).encode()
    request = urllib.request.Request(
        f"{PLUGGY_API}/auth",
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            api_key = json.load(response)["apiKey"]
    except urllib.error.HTTPError as error:
        raise HTTPException(
            status_code=400,
            detail=f"A Pluggy rejeitou as credenciais (HTTP {error.code}).",
        ) from error
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as error:
        raise HTTPException(status_code=502, detail="Não foi possível validar as credenciais na Pluggy.") from error

    for item_id in item_ids:
        item_request = urllib.request.Request(
            f"{PLUGGY_API}/items/{urllib.parse.quote(item_id, safe='')}",
            headers={"X-API-KEY": api_key, "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(item_request, timeout=20):
                pass
        except urllib.error.HTTPError as error:
            raise HTTPException(
                status_code=400,
                detail=f"A Pluggy não encontrou uma conexão informada (HTTP {error.code}).",
            ) from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise HTTPException(status_code=502, detail="Não foi possível validar uma conexão Pluggy.") from error


def _save_credentials(client_id: str, client_secret: str, item_ids: list[str]) -> None:
    values = {
        "PLUGGY_CLIENT_ID": client_id,
        "PLUGGY_CLIENT_SECRET": client_secret,
        "PLUGGY_ITEM_IDS": ",".join(item_ids),
    }
    if any(any(char in value for char in "\r\n\x00") for value in values.values()):
        raise HTTPException(status_code=422, detail="As credenciais contêm caracteres inválidos.")
    existing = ARQUIVO_ENV.read_text(encoding="utf-8") if ARQUIVO_ENV.exists() else ""
    seen: set[str] = set()
    output = []
    for line in existing.splitlines():
        key = line.partition("=")[0].strip()
        if key in values:
            if key not in seen:
                output.append(f"{key}={values[key]}")
                seen.add(key)
        else:
            output.append(line)
    for key, value in values.items():
        if key not in seen:
            output.append(f"{key}={value}")

    ARQUIVO_ENV.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temp_path = tempfile.mkstemp(prefix=".prisma-env-", dir=ARQUIVO_ENV.parent)
    try:
        try:
            os.fchmod(file_descriptor, 0o600)
        except (AttributeError, OSError):
            pass
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temp_file:
            temp_file.write("\n".join(output).rstrip() + "\n")
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_path, ARQUIVO_ENV)
    except OSError as error:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise HTTPException(status_code=500, detail="Não foi possível salvar as configurações locais.") from error
    for key, value in values.items():
        os.environ[key] = value


@app.put("/api/settings/credentials")
async def save_credentials(request: CredentialsRequest) -> dict[str, str]:
    client_id = request.client_id.strip()
    client_secret = request.client_secret.strip()
    item_ids = [item.strip() for item in request.item_ids if item.strip()]
    if not client_id or not client_secret or not item_ids:
        raise HTTPException(status_code=422, detail="Informe Client ID, Client Secret e ao menos um itemId.")
    if len(set(item_ids)) != len(item_ids) or any(len(item_id) > 200 for item_id in item_ids):
        raise HTTPException(status_code=422, detail="Confira os itemIds informados.")
    await asyncio.to_thread(_test_credentials, client_id, client_secret, item_ids)
    await asyncio.to_thread(_save_credentials, client_id, client_secret, item_ids)
    return {"message": "Conexões verificadas e credenciais salvas com segurança local."}


async def _run_sync() -> None:
    global _sync_state
    script = APP_AGENT_DIR / "gerar_banco.py"
    _sync_state.update(
        running=True,
        succeeded=None,
        message="Sincronizando dados da Pluggy…",
        started_at=datetime.now(BRAZIL_TIME).isoformat(),
        finished_at=None,
    )
    try:
        if not script.is_file():
            raise RuntimeError("Gerador de dados não encontrado.")
        if DATABASE.is_file():
            with _database() as connection:
                if _uses_android_schema(connection):
                    raise RuntimeError(ANDROID_SYNC_DISABLED)
        environment = os.environ.copy()
        environment["PRISMA_ENV_FILE"] = str(ARQUIVO_ENV)
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(script),
            cwd=str(RAIZ),
            env=environment,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            await asyncio.wait_for(process.communicate(), timeout=MAX_SYNC_SECONDS)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise RuntimeError("A sincronização excedeu o tempo limite.")
        if process.returncode != 0:
            raise RuntimeError("A Pluggy não concluiu a sincronização. Confira as credenciais e o serviço local.")
        _sync_state.update(succeeded=True, message="Sincronização concluída.")
    except (OSError, RuntimeError) as error:
        _sync_state.update(succeeded=False, message=str(error))
    finally:
        _sync_state.update(running=False, finished_at=datetime.now(BRAZIL_TIME).isoformat())


@app.post("/api/sync", status_code=202)
async def start_sync() -> dict[str, Any]:
    global _sync_task
    if DATABASE.is_file():
        with _database() as connection:
            if _uses_android_schema(connection):
                raise HTTPException(status_code=409, detail=ANDROID_SYNC_DISABLED)
    if not (
        os.getenv("PLUGGY_CLIENT_ID")
        and os.getenv("PLUGGY_CLIENT_SECRET")
        and os.getenv("PLUGGY_ITEM_IDS")
    ):
        raise HTTPException(status_code=409, detail="Configure e teste as credenciais da Pluggy antes de sincronizar.")
    if _sync_task is not None and not _sync_task.done():
        return dict(_sync_state)
    _sync_state.update(
        running=True,
        succeeded=None,
        message="Sincronizando dados da Pluggy…",
        started_at=datetime.now().astimezone().isoformat(),
        finished_at=None,
    )
    _sync_task = asyncio.create_task(_run_sync())
    return dict(_sync_state)


@app.get("/api/sync")
def sync_status() -> dict[str, Any]:
    return dict(_sync_state)


@app.post("/api/assistant/chat")
async def assistant_chat(request: ChatRequest) -> dict[str, Any]:
    global _orchestrator
    message = request.mensagem.strip()
    if not message:
        raise HTTPException(status_code=422, detail="A mensagem não pode estar vazia.")
    if _orchestrator is None:
        from orquestrador.grafo import Orquestrador

        _orchestrator = Orquestrador()
    return await _orchestrator.perguntar(message, request.conversa_id)


if DIST.joinpath("assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="web-assets")


@app.get("/{path:path}")
def web_app(path: str):
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Endpoint não encontrado.")
    index = DIST / "index.html"
    requested = (DIST / path).resolve()
    if index.is_file() and requested.is_relative_to(DIST.resolve()) and requested.is_file():
        return FileResponse(requested)
    if index.is_file():
        return FileResponse(index)
    raise HTTPException(status_code=404, detail="Interface Web ainda não foi compilada.")
