import os
import sqlite3
from datetime import date, datetime, timezone

from fastapi.testclient import TestClient

from web import api


def _database(path):
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE vw_registers (
            transacao_id TEXT, data TEXT, descricao TEXT, estabelecimento TEXT,
            valor REAL, valor_gasto REAL, valor_entrada REAL, categoria_id TEXT,
            categoria TEXT, categoria_manual INTEGER, conta TEXT, banco TEXT, pendente INTEGER, parcela INTEGER,
            total_parcelas INTEGER, tipo TEXT
        );
        CREATE TABLE transaction_fact (id TEXT, chave_estavel TEXT);
        CREATE TABLE category_dim (id TEXT, categoria_pai_id TEXT, nivel INTEGER, nome TEXT);
        CREATE TABLE category_override (
            chave_transacao TEXT PRIMARY KEY, categoria_id TEXT, atualizado_em TEXT
        );
        INSERT INTO transaction_fact VALUES ('jan', 'stable-jan'), ('feb', 'stable-feb'),
            ('mar', 'stable-mar'), ('food', 'stable-food'), ('income', 'stable-income');
        INSERT INTO category_dim VALUES
            ('svc', NULL, 1, 'Serviços'), ('food', NULL, 1, 'Mercado'), ('income', NULL, 1, 'Renda');
        CREATE TABLE vw_contas (
            conta TEXT, banco TEXT, tipo_conta TEXT, saldo REAL, fatura_aberta REAL,
            fatura_fechada REAL, vencimento_fatura_fechada TEXT, limite_disponivel REAL,
            limite_total REAL, pagamento_minimo REAL, situacao_fatura_fechada TEXT
        );
        INSERT INTO vw_contas VALUES
            ('Conta principal', 'Banco Prisma', 'conta', 2500, NULL, NULL, NULL, NULL, NULL, NULL, NULL),
            ('Cartão', 'Banco Prisma', 'cartao', NULL, 400, 350, '2025-04-10', 1600, 2000, 50, 'a pagar');
        INSERT INTO vw_registers VALUES
            ('jan', '2025-01-08', 'Assinatura', 'Clube Prisma', -40, 40, 0, 'svc', 'Serviços', 0, 'Conta principal', 'Banco Prisma', 0, NULL, NULL, 'gasto'),
            ('feb', '2025-02-08', 'Assinatura', 'Clube Prisma', -42, 42, 0, 'svc', 'Serviços', 0, 'Conta principal', 'Banco Prisma', 0, NULL, NULL, 'gasto'),
            ('mar', '2025-03-08', 'Assinatura', 'Clube Prisma', -41, 41, 0, 'svc', 'Serviços', 0, 'Conta principal', 'Banco Prisma', 0, NULL, NULL, 'gasto'),
            ('food', '2025-03-12', 'Mercado', 'Mercado Central', -120, 120, 0, 'food', 'Mercado', 0, 'Conta principal', 'Banco Prisma', 0, NULL, NULL, 'gasto'),
            ('income', '2025-03-15', 'Salário', NULL, 3000, 0, 3000, 'income', 'Renda', 0, 'Conta principal', 'Banco Prisma', 0, NULL, NULL, 'entrada');
        """
    )
    connection.commit()
    connection.close()


def _android_database(path):
    last_sync = int(datetime(2025, 3, 15, tzinfo=timezone.utc).timestamp() * 1000)
    due_day = (date(2025, 4, 10) - date(1970, 1, 1)).days
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE item_dim (id TEXT, bankName TEXT, lastSyncAt INTEGER);
            CREATE TABLE account_dim (
                id TEXT, itemId TEXT, type TEXT, name TEXT, balanceCents INTEGER,
                creditLimitCents INTEGER, availableLimitCents INTEGER, balanceDueDateEpochDay INTEGER
            );
            CREATE TABLE transaction_fact (id TEXT, accountId TEXT, dateEpochDay INTEGER);
            CREATE TABLE category_dim (id TEXT, name TEXT, originalName TEXT);
            CREATE TABLE category_override (
                transactionId TEXT PRIMARY KEY, categoryId TEXT, updatedAtMillis INTEGER
            );
            CREATE TABLE vw_registers (
                transacao_id TEXT, data TEXT, descricao TEXT, estabelecimento TEXT,
                valor REAL, valor_gasto REAL, valor_entrada REAL, categoria_id TEXT,
                categoria TEXT, categoria_manual INTEGER, conta TEXT, banco TEXT, pendente INTEGER,
                parcela INTEGER, total_parcelas INTEGER, tipo TEXT
            );
            """
        )
        connection.execute("INSERT INTO item_dim VALUES ('item-1', 'Banco Teste', ?)", (last_sync,))
        connection.executemany(
            "INSERT INTO account_dim VALUES (?, 'item-1', ?, ?, ?, ?, ?, ?)",
            [
                ("bank-1", "BANK", "Conta principal", 250_000, None, None, None),
                ("card-1", "CREDIT", "Cartão", 40_000, 200_000, 160_000, due_day),
            ],
        )
        connection.execute("INSERT INTO transaction_fact VALUES ('tx-1', 'bank-1', 20158)")
        connection.execute("INSERT INTO category_dim VALUES ('food', 'Mercado', 'Grocery')")
        connection.execute(
            "INSERT INTO vw_registers VALUES "
            "('tx-1', '2025-03-12', 'Mercado', 'Mercado Central', -50, 50, 0, "
            "'food', 'Mercado', 0, 'Conta principal', 'Banco Teste', 0, NULL, NULL, 'gasto')"
        )


def test_transactions_filters_use_bound_values(tmp_path, monkeypatch):
    database = tmp_path / "finance.db"
    _database(database)
    monkeypatch.setattr(api, "DATABASE", database)
    client = TestClient(api.app)

    response = client.get(
        "/api/transactions",
        params={"query": "mercado", "category": "food' OR 1=1 --", "period": "all"},
        headers={"host": "127.0.0.1"},
    )

    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert response.json()["items"] == []


def test_transaction_search_ignores_accents_and_treats_wildcards_literally(tmp_path, monkeypatch):
    database = tmp_path / "finance.db"
    _database(database)
    monkeypatch.setattr(api, "DATABASE", database)
    client = TestClient(api.app)
    headers = {"host": "127.0.0.1"}

    accented = client.get("/api/transactions?query=mercádo", headers=headers)
    wildcard = client.get("/api/transactions?query=%25", headers=headers)

    assert accented.status_code == 200
    assert [item["id"] for item in accented.json()["items"]] == ["food"]
    assert wildcard.json()["total"] == 0


def test_category_override_is_validated_and_can_be_restored(tmp_path, monkeypatch):
    database = tmp_path / "finance.db"
    _database(database)
    monkeypatch.setattr(api, "DATABASE", database)
    client = TestClient(api.app)
    headers = {"host": "127.0.0.1"}

    updated = client.put(
        "/api/transactions/mar/category",
        json={"category_id": "food"},
        headers=headers,
    )
    missing = client.put("/api/transactions/mar/category", json={}, headers=headers)
    invalid = client.put(
        "/api/transactions/mar/category",
        json={"category_id": "not-a-category"},
        headers=headers,
    )
    restored = client.put(
        "/api/transactions/mar/category",
        json={"category_id": None},
        headers=headers,
    )

    assert updated.status_code == 200
    assert missing.status_code == 422
    assert invalid.status_code == 422
    assert restored.status_code == 200
    connection = sqlite3.connect(database)
    assert connection.execute("SELECT COUNT(*) FROM category_override").fetchone()[0] == 0
    connection.close()


def test_categories_returns_local_catalog(tmp_path, monkeypatch):
    database = tmp_path / "finance.db"
    _database(database)
    monkeypatch.setattr(api, "DATABASE", database)
    client = TestClient(api.app)

    response = client.get("/api/categories", headers={"host": "127.0.0.1"})

    assert response.status_code == 200
    assert response.json()[0] == {"id": "food", "name": "Mercado", "parentId": None, "level": 1}


def test_credentials_reject_more_than_five_connections():
    client = TestClient(api.app)

    response = client.put(
        "/api/settings/credentials",
        json={
            "client_id": "id",
            "client_secret": "secret",
            "item_ids": ["one", "two", "three", "four", "five", "six"],
        },
        headers={"host": "127.0.0.1"},
    )

    assert response.status_code == 422


def test_summary_calculates_month_totals_and_recurring(tmp_path, monkeypatch):
    database = tmp_path / "finance.db"
    _database(database)
    monkeypatch.setattr(api, "DATABASE", database)
    client = TestClient(api.app)

    response = client.get("/api/summaries?month=2025-03", headers={"host": "127.0.0.1"})

    assert response.status_code == 200
    result = response.json()
    assert result["expense"] == 161
    assert result["income"] == 3000
    assert result["net"] == 2839
    assert result["categories"][0]["name"] == "Mercado"
    assert result["topExpenses"][0]["id"] == "food"
    assert result["recurring"][0]["name"] == "Clube Prisma"
    assert len(result["evolution"]) == 6


def test_overview_reads_account_and_month_data(tmp_path, monkeypatch):
    database = tmp_path / "finance.db"
    _database(database)
    monkeypatch.setattr(api, "DATABASE", database)
    monkeypatch.setattr(api, "_today", lambda: date(2025, 3, 20))
    client = TestClient(api.app)

    response = client.get("/api/overview", headers={"host": "127.0.0.1"})

    assert response.status_code == 200
    result = response.json()
    assert result["bankBalance"] == 2500
    assert result["cardBills"] == 400
    assert result["monthExpense"] == 161
    assert len(result["recentTransactions"]) == 5


def test_android_database_supports_overview_categories_and_settings(tmp_path, monkeypatch):
    database = tmp_path / "android.db"
    _android_database(database)
    monkeypatch.setattr(api, "DATABASE", database)
    monkeypatch.setattr(api, "_today", lambda: date(2025, 3, 20))
    client = TestClient(api.app)
    headers = {"host": "127.0.0.1"}

    overview = client.get("/api/overview", headers=headers)
    categories = client.get("/api/categories", headers=headers)
    settings = client.get("/api/settings", headers=headers)

    assert overview.status_code == 200
    assert overview.json()["bankBalance"] == 2500
    assert overview.json()["cardBills"] is None
    assert overview.json()["accounts"][1]["saldo"] == 400
    assert overview.json()["accounts"][1]["fatura_aberta"] is None
    assert overview.json()["lastSync"] == "2025-03-15T00:00:00+00:00"
    assert categories.json() == [{"id": "food", "name": "Mercado", "parentId": None, "level": 1}]
    assert settings.json()["lastSync"] == overview.json()["lastSync"]
    assert settings.json()["syncSupported"] is False
    assert "schema Android" in settings.json()["syncDisabledReason"]


def test_android_database_can_save_category_override_but_blocks_pluggy_sync(tmp_path, monkeypatch):
    database = tmp_path / "android.db"
    _android_database(database)
    monkeypatch.setattr(api, "DATABASE", database)
    client = TestClient(api.app)
    headers = {"host": "127.0.0.1"}

    updated = client.put(
        "/api/transactions/tx-1/category",
        json={"category_id": "food"},
        headers=headers,
    )
    sync = client.post("/api/sync", headers=headers)

    assert updated.status_code == 200
    assert sync.status_code == 409
    assert "schema Android" in sync.json()["detail"]
    with sqlite3.connect(database) as connection:
        override = connection.execute(
            "SELECT transactionId, categoryId, updatedAtMillis FROM category_override"
        ).fetchone()
    assert override[:2] == ("tx-1", "food")
    assert isinstance(override[2], int)


def test_missing_database_reports_actionable_error(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "DATABASE", tmp_path / "missing.db")
    client = TestClient(api.app)

    response = client.get("/api/transactions", headers={"host": "127.0.0.1"})

    assert response.status_code == 503
    assert "Banco local não encontrado" in response.json()["detail"]


def test_mutating_request_rejects_untrusted_browser_origin():
    client = TestClient(api.app)

    response = client.post(
        "/api/sync",
        headers={"host": "127.0.0.1", "origin": "http://attacker.example"},
    )

    assert response.status_code == 403


def test_assistant_rejects_blank_message():
    client = TestClient(api.app)

    response = client.post(
        "/api/assistant/chat",
        json={"mensagem": "   ", "conversa_id": "test-conversation"},
        headers={"host": "127.0.0.1"},
    )

    assert response.status_code == 422


def test_credentials_are_saved_locally_without_returning_values(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("GOOGLE_API_KEY=keep-this\n", encoding="utf-8")
    monkeypatch.setattr(api, "ARQUIVO_ENV", env_file)
    for key in ("PLUGGY_CLIENT_ID", "PLUGGY_CLIENT_SECRET", "PLUGGY_ITEM_IDS"):
        monkeypatch.setenv(key, "previous-value")

    api._save_credentials("pluggy-id", "pluggy-secret", ["item-1", "item-2"])

    saved = env_file.read_text(encoding="utf-8")
    assert "GOOGLE_API_KEY=keep-this" in saved
    assert "PLUGGY_CLIENT_SECRET=pluggy-secret" in saved
    if os.name != "nt":  # Windows não suporta permissões POSIX
        assert env_file.stat().st_mode & 0o777 == 0o600
