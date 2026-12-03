"""Base de dados SQLite (ficheiro persistente em DATA_DIR)."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator

from . import config

CATEGORIES = ("carne", "peixe", "vegan")
CATEGORY_LABELS = {"carne": "Carne", "peixe": "Peixe", "vegan": "Vegan"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL,
    email         TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT    NOT NULL,
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS menus (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    meal_date  TEXT    NOT NULL UNIQUE,          -- AAAA-MM-DD
    notes      TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS dishes (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_id   INTEGER NOT NULL REFERENCES menus(id) ON DELETE CASCADE,
    category  TEXT    NOT NULL CHECK (category IN ('carne','peixe','vegan')),
    name      TEXT    NOT NULL,
    position  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_dishes_menu ON dishes(menu_id);

CREATE TABLE IF NOT EXISTS orders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    meal_date    TEXT    NOT NULL,
    dish_id      INTEGER REFERENCES dishes(id) ON DELETE SET NULL,
    category     TEXT    NOT NULL,
    dish_name    TEXT    NOT NULL,               -- cópia do nome no momento do pedido
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL,
    confirmed_at TEXT,                           -- check-in no dia do almoço
    email_status TEXT    NOT NULL DEFAULT 'pendente',
    email_error  TEXT    NOT NULL DEFAULT '',
    UNIQUE (user_id, meal_date)
);
CREATE INDEX IF NOT EXISTS idx_orders_date ON orders(meal_date);

-- Definições editáveis pela Administração (ex.: conta SMTP); sobrepõem-se ao .env
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Contas de email que recebem os PDFs (se vazio, usa KITCHEN_EMAIL do .env)
CREATE TABLE IF NOT EXISTS email_recipients (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL DEFAULT '',
    email           TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    receive_orders  INTEGER NOT NULL DEFAULT 1,   -- PDF de cada pedido
    receive_reports INTEGER NOT NULL DEFAULT 1,   -- PDF final de confirmados / listas
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT    NOT NULL
);
"""

# Colunas acrescentadas em versões posteriores (migração automática de bases antigas)
MIGRATIONS = {
    "users": [
        ("role", "TEXT NOT NULL DEFAULT 'user'"),     # 'user' (colaborador) ou 'kitchen' (cozinha)
        ("active", "INTEGER NOT NULL DEFAULT 1"),
        ("email_verified", "INTEGER NOT NULL DEFAULT 1"),     # contas de Administração: 0 até confirmar
        ("verify_token", "TEXT NOT NULL DEFAULT ''"),         # hash do código enviado por email
        ("verify_expires", "TEXT NOT NULL DEFAULT ''"),
        ("company", "TEXT NOT NULL DEFAULT ''"),            # Nova Imagem / Showreel / Light Film
    ],
    "menus": [
        ("list_sent_at", "TEXT NOT NULL DEFAULT ''"),       # quando a lista de pedidos foi fechada/enviada
        ("list_status", "TEXT NOT NULL DEFAULT ''"),        # enviada / guardada / erro: ...
    ],
}
ROLES = ("user", "kitchen", "sysadmin")
ROLE_LABELS = {"user": "Colaborador", "kitchen": "Cozinha", "sysadmin": "Administração"}


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.PDF_DIR.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        from . import printers  # tabela das impressoras de rede
        printers.init(conn)
        for table, columns in MIGRATIONS.items():
            existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            for name, ddl in columns:
                if name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
        conn.commit()
    finally:
        conn.close()


def menu_with_dishes(conn: sqlite3.Connection, meal_date: str) -> dict | None:
    menu = conn.execute("SELECT * FROM menus WHERE meal_date = ?", (meal_date,)).fetchone()
    if not menu:
        return None
    rows = conn.execute(
        "SELECT id, category, name FROM dishes WHERE menu_id = ? ORDER BY position, id",
        (menu["id"],),
    ).fetchall()
    dishes = {c: [] for c in CATEGORIES}
    for r in rows:
        dishes[r["category"]].append({"id": r["id"], "name": r["name"]})
    return {
        "id": menu["id"],
        "meal_date": menu["meal_date"],
        "notes": menu["notes"],
        "updated_at": menu["updated_at"],
        "list_sent_at": menu["list_sent_at"],
        "list_status": menu["list_status"],
        "dishes": dishes,
    }


def day_orders(conn: sqlite3.Connection, meal_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT o.id, o.meal_date, o.category, o.dish_name, o.created_at, o.updated_at,
               o.confirmed_at, o.email_status, o.email_error,
               u.id AS user_id, u.name AS user_name, u.email AS user_email, u.company AS company
          FROM orders o JOIN users u ON u.id = o.user_id
         WHERE o.meal_date = ?
         ORDER BY CASE o.category WHEN 'carne' THEN 0 WHEN 'peixe' THEN 1 ELSE 2 END,
                  u.name COLLATE NOCASE
        """,
        (meal_date,),
    ).fetchall()
    return [dict(r) for r in rows]


def totals(orders: list[dict], only_confirmed: bool) -> dict:
    result = {c: 0 for c in CATEGORIES}
    for o in orders:
        if only_confirmed and not o["confirmed_at"]:
            continue
        if o["category"] in result:
            result[o["category"]] += 1
    result["total"] = sum(result[c] for c in CATEGORIES)
    return result
