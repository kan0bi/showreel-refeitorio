"""Base de dados SQLite (ficheiro persistente em DATA_DIR)."""
from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

from . import config

log = logging.getLogger("refeitorio.db")

CATEGORIES = ("carne", "peixe", "vegan", "dieta")
# «Sem escolha»: quem não reservou até ao prazo confirma o almoço no próprio dia e come o que houver
NO_CHOICE = "sem_escolha"
NO_CHOICE_LABEL = "Sem escolha"
# categorias que se contam nas listas e nos totais (as da ementa + «Sem escolha»)
COUNT_CATEGORIES = CATEGORIES + (NO_CHOICE,)
CATEGORY_LABELS = {"carne": "Carne", "peixe": "Peixe", "vegan": "Vegan", "dieta": "Dieta", NO_CHOICE: NO_CHOICE_LABEL}
# Estrutura da ementa de cada dia: 2 pratos de carne (1 de carne vermelha + 1 de carne branca),
# 1 de peixe, 1 vegan e 1 de dieta
CATEGORY_LIMITS = {"carne": 2, "peixe": 1, "vegan": 1, "dieta": 1}
# Separadores dentro da categoria Carne (cada um com 1 prato)
MEAT_KINDS = ("vermelha", "branca")
KIND_LABELS = {"vermelha": "Carne vermelha", "branca": "Carne branca"}


def dish_label(category: str, kind: str = "") -> str:
    """Ex.: 'Carne vermelha', 'Carne branca', 'Peixe'."""
    if category == "carne" and kind in KIND_LABELS:
        return KIND_LABELS[kind]
    return CATEGORY_LABELS.get(category, category)


# Ordem das categorias nas consultas SQL (ORDER BY ... )
CATEGORY_ORDER_SQL = "CASE {col} WHEN 'carne' THEN 0 WHEN 'peixe' THEN 1 WHEN 'vegan' THEN 2 WHEN 'dieta' THEN 3 WHEN 'sem_escolha' THEN 4 ELSE 9 END"
# Versão do esquema da base de dados (PRAGMA user_version). Aumentar sempre que houver uma migração nova.
SCHEMA_VERSION = 7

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
    category  TEXT    NOT NULL CHECK (category IN ('carne','peixe','vegan','dieta')),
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

-- Fotografia de perfil (pequena, já reduzida no telemóvel/browser)
CREATE TABLE IF NOT EXISTS user_avatars (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    mime       TEXT    NOT NULL,
    data       BLOB    NOT NULL,
    updated_at TEXT    NOT NULL
);

-- Convites: almoços para convidados (visitas, clientes…) pedidos por um utilizador e registados na conta dele
CREATE TABLE IF NOT EXISTS guest_orders (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    host_user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    meal_date     TEXT    NOT NULL,
    guest_name    TEXT    NOT NULL,
    dish_id       INTEGER REFERENCES dishes(id) ON DELETE SET NULL,
    category      TEXT    NOT NULL,
    dish_kind     TEXT    NOT NULL DEFAULT '',
    dish_name     TEXT    NOT NULL,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    confirmed_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_guest_orders_date ON guest_orders(meal_date);
CREATE INDEX IF NOT EXISTS idx_guest_orders_host ON guest_orders(host_user_id, meal_date);

-- Convites para jantar: sem escolha de prato (o que houver disponível na cozinha), registados na conta de quem convida
CREATE TABLE IF NOT EXISTS guest_dinners (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    host_user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    meal_date     TEXT    NOT NULL,
    guest_name    TEXT    NOT NULL,
    company       TEXT    NOT NULL DEFAULT '',
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_guest_dinners_date ON guest_dinners(meal_date);
CREATE INDEX IF NOT EXISTS idx_guest_dinners_host ON guest_dinners(host_user_id, meal_date);
"""


def day_dinners(conn, meal_date: str) -> list[dict]:
    """Jantares de convidados de um dia (para a cozinha), com quem convidou e a empresa."""
    rows = conn.execute(
        "SELECT d.id, d.meal_date, d.guest_name, COALESCE(NULLIF(d.company, ''), u.company) AS company, "
        "u.name AS host_name, d.created_at FROM guest_dinners d JOIN users u ON u.id = d.host_user_id "
        "WHERE d.meal_date = ? ORDER BY company, d.guest_name COLLATE NOCASE", (meal_date,)).fetchall()
    return [dict(r) for r in rows]

# Todas as refeições de um dia: as reservas dos utilizadores + as dos seus convidados.
# Os convidados têm id negativo (para não se confundirem com as reservas normais) e o nome
# «Fulano (convidado de Ana Martins)»; contam para a empresa escolhida no convite
# (ou, se não foi escolhida, para a empresa de quem convidou).
GUEST_LABEL = "convidado de"
MEALS_SQL = """
    SELECT o.id AS id, o.meal_date, o.category, o.dish_kind AS kind, o.dish_name, o.created_at, o.updated_at,
           o.confirmed_at, o.email_status, o.email_error,
           u.id AS user_id, u.name AS user_name, u.email AS user_email, u.company AS company,
           u.avatar_emoji AS emoji, (SELECT a.updated_at FROM user_avatars a WHERE a.user_id = u.id) AS avatar_at,
           0 AS is_guest, '' AS guest_name, '' AS host_name
      FROM orders o JOIN users u ON u.id = o.user_id
    UNION ALL
    SELECT -g.id AS id, g.meal_date, g.category, g.dish_kind AS kind, g.dish_name, g.created_at, g.updated_at,
           g.confirmed_at, 'convidado' AS email_status, '' AS email_error,
           u.id AS user_id, g.guest_name || ' (""" + GUEST_LABEL + """ ' || u.name || ')' AS user_name,
           u.email AS user_email, COALESCE(NULLIF(g.company, ''), u.company) AS company,
           '👤' AS emoji, NULL AS avatar_at,
           1 AS is_guest, g.guest_name AS guest_name, u.name AS host_name
      FROM guest_orders g JOIN users u ON u.id = g.host_user_id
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
        ("avatar_emoji", "TEXT NOT NULL DEFAULT ''"),       # emoji escolhido para o perfil
        ("can_invite", "INTEGER NOT NULL DEFAULT 0"),       # a Administração deixa pedir almoço para convidados
    ],
    "guest_orders": [
        ("company", "TEXT NOT NULL DEFAULT ''"),            # empresa do convidado (vazio = a de quem convidou)
    ],
    "menus": [
        ("list_sent_at", "TEXT NOT NULL DEFAULT ''"),       # quando a lista de pedidos foi fechada/enviada
        ("list_status", "TEXT NOT NULL DEFAULT ''"),        # enviada / guardada / erro: ...
        ("list_printed_at", "TEXT NOT NULL DEFAULT ''"),    # quando a lista saiu na impressora (às 17h00)
    ],
    "dishes": [
        ("kind", "TEXT NOT NULL DEFAULT ''"),               # carne: 'vermelha' ou 'branca'
    ],
    "orders": [
        ("dish_kind", "TEXT NOT NULL DEFAULT ''"),          # cópia do tipo de carne do prato escolhido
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


def backup_file(reason: str) -> str:
    """Cópia completa e consistente da base de dados (data/backups/). Devolve o caminho."""
    if not config.DB_PATH.exists():
        return ""
    folder = config.DATA_DIR / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"refeitorio-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{reason}.db"
    src = sqlite3.connect(config.DB_PATH, timeout=30)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    # guarda só as 20 cópias automáticas mais recentes
    old = sorted(folder.glob("refeitorio-*-atualizacao-*.db"))
    for f in old[:-20]:
        f.unlink(missing_ok=True)
    return str(target)


def _rebuild_dishes(conn: sqlite3.Connection) -> None:
    """Acrescenta a categoria Dieta à tabela dos pratos (o SQLite não deixa alterar um CHECK).
    Copia todos os pratos tal como estão, com os mesmos números — as reservas continuam ligadas.
    (Procedimento recomendado pelo SQLite: tabela nova → copiar → apagar a antiga → mudar o nome.)"""
    conn.execute("DROP TABLE IF EXISTS dishes_nova")
    conn.execute("""CREATE TABLE dishes_nova (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        menu_id   INTEGER NOT NULL REFERENCES menus(id) ON DELETE CASCADE,
        category  TEXT    NOT NULL CHECK (category IN ('carne','peixe','vegan','dieta')),
        name      TEXT    NOT NULL,
        position  INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("INSERT INTO dishes_nova (id, menu_id, category, name, position) "
                 "SELECT id, menu_id, category, name, position FROM dishes")
    before = conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0]
    after = conn.execute("SELECT COUNT(*) FROM dishes_nova").fetchone()[0]
    if before != after:
        raise RuntimeError(f"cópia dos pratos incompleta ({after} de {before})")
    conn.execute("DROP TABLE dishes")
    conn.execute("ALTER TABLE dishes_nova RENAME TO dishes")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dishes_menu ON dishes(menu_id)")


def init() -> None:
    """Cria ou atualiza a base de dados SEM apagar nada.

    Regras para versões novas: só se acrescentam tabelas/colunas; nunca se apagam dados.
    Antes de qualquer alteração à estrutura é feita uma cópia completa em data/backups/."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.PDF_DIR.mkdir(parents=True, exist_ok=True)
    existed = config.DB_PATH.exists() and config.DB_PATH.stat().st_size > 0
    conn = connect()
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if existed and tables and version < SCHEMA_VERSION:
            conn.close()
            path = backup_file(f"atualizacao-v{version}-para-v{SCHEMA_VERSION}")
            log.warning("Base de dados a atualizar (v%s → v%s). Cópia de segurança: %s", version, SCHEMA_VERSION, path)
            conn = connect()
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

        dishes_sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='dishes'").fetchone()[0]
        if "'dieta'" not in dishes_sql:
            # sem verificação de chaves estrangeiras durante a cópia, para as reservas não perderem o prato
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("BEGIN IMMEDIATE")
            try:
                _rebuild_dishes(conn)
                problems = conn.execute("PRAGMA foreign_key_check").fetchall()
                if problems:
                    raise RuntimeError(f"verificação das ligações falhou: {len(problems)} problema(s)")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.execute("PRAGMA foreign_keys = ON")
            log.warning("Categoria «Dieta» acrescentada à base de dados (pratos e reservas mantidos).")
        if version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    finally:
        conn.close()


def menu_with_dishes(conn: sqlite3.Connection, meal_date: str) -> dict | None:
    menu = conn.execute("SELECT * FROM menus WHERE meal_date = ?", (meal_date,)).fetchone()
    if not menu:
        return None
    rows = conn.execute(
        "SELECT id, category, name, kind FROM dishes WHERE menu_id = ? "
        "ORDER BY CASE kind WHEN 'vermelha' THEN 0 WHEN 'branca' THEN 1 ELSE 2 END, position, id",
        (menu["id"],),
    ).fetchall()
    dishes = {c: [] for c in CATEGORIES}
    for r in rows:
        dishes.setdefault(r["category"], []).append(
            {"id": r["id"], "name": r["name"], "kind": r["kind"], "label": dish_label(r["category"], r["kind"])})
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
    """Refeições do dia (reservas + convidados), por categoria e nome."""
    rows = conn.execute(
        "SELECT * FROM (" + MEALS_SQL + ") m WHERE m.meal_date = ? ORDER BY "
        + CATEGORY_ORDER_SQL.format(col="m.category") + ", m.kind DESC, m.user_name COLLATE NOCASE",
        (meal_date,),
    ).fetchall()
    return [dict(r) for r in rows]


def meals_count(conn: sqlite3.Connection, where: str, params: tuple) -> int:
    """Conta reservas + convidados (ex.: where='meal_date = ?')."""
    return (conn.execute(f"SELECT COUNT(*) FROM orders WHERE {where}", params).fetchone()[0]
            + conn.execute(f"SELECT COUNT(*) FROM guest_orders WHERE {where}", params).fetchone()[0])


def meat_counts(orders) -> dict:
    """Divisão da Carne: carne vermelha, carne branca e outros pratos de carne (ementas antigas, sem tipo)."""
    result = {"carne_vermelha": 0, "carne_branca": 0, "carne_outros": 0}
    for o in orders:
        if o["category"] != "carne":
            continue
        kind = o["kind"] if "kind" in o.keys() else ""
        result["carne_" + kind if kind in MEAT_KINDS else "carne_outros"] += 1
    return result


# Caixas coloridas dos totais: a Carne divide-se em duas caixas (vermelha e branca)
BOXES = (("carne_vermelha", "Carne vermelha", "carne"), ("carne_branca", "Carne branca", "carne_branca"),
         ("peixe", "Peixe", "peixe"), ("vegan", "Vegan", "vegan"), ("dieta", "Dieta", "dieta"),
         (NO_CHOICE, NO_CHOICE_LABEL, NO_CHOICE))
# caixas que só aparecem quando têm refeições (ex.: «Sem escolha», que só existe no próprio dia)
OPTIONAL_BOXES = (NO_CHOICE,)


def count_columns(rows) -> tuple:
    """Colunas das tabelas por categoria: a de «Sem escolha» só aparece quando há alguma."""
    return COUNT_CATEGORIES if any(r.get(NO_CHOICE) for r in rows) else CATEGORIES


# título curto para as colunas das tabelas
COLUMN_LABELS = {**CATEGORY_LABELS, NO_CHOICE: "S/ escolha"}


def boxes_for(t: dict) -> tuple:
    return tuple(b for b in BOXES if b[0] not in OPTIONAL_BOXES or t.get(b[0]))


def box_note(t: dict, key: str) -> str:
    """Nota pequena na caixa da carne vermelha quando há reservas de carne de ementas antigas (sem tipo)."""
    if key == "carne_vermelha" and t.get("carne_outros"):
        return f"+ {t['carne_outros']} de carne sem tipo (ementas antigas)"
    return ""


def totals(orders: list[dict], only_confirmed: bool) -> dict:
    result = {c: 0 for c in COUNT_CATEGORIES}
    counted = []
    for o in orders:
        if only_confirmed and not o["confirmed_at"]:
            continue
        if o["category"] in result:
            result[o["category"]] += 1
            counted.append(o)
    result["total"] = sum(result[c] for c in COUNT_CATEGORIES)
    result.update(meat_counts(counted))
    return result
