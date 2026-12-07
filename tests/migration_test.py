"""Teste de atualização: python tests/migration_test.py

Cria uma base de dados com a estrutura da versão anterior (com contas, ementas, reservas e definições),
corre a atualização e confirma que NADA se perdeu: mesmas contas, palavras-passe, ementas, pratos, reservas
(ainda ligadas aos pratos), definições — e que foi feita uma cópia de segurança antes de atualizar.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Estrutura da versão 1 (antes da categoria Dieta, das fotografias e do user_version)
OLD_SCHEMA = """
CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE, password_hash TEXT NOT NULL, created_at TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user', active INTEGER NOT NULL DEFAULT 1, email_verified INTEGER NOT NULL DEFAULT 1,
  verify_token TEXT NOT NULL DEFAULT '', verify_expires TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT '');
CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT, meal_date TEXT NOT NULL UNIQUE, notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, list_sent_at TEXT NOT NULL DEFAULT '', list_status TEXT NOT NULL DEFAULT '');
CREATE TABLE dishes (id INTEGER PRIMARY KEY AUTOINCREMENT, menu_id INTEGER NOT NULL REFERENCES menus(id) ON DELETE CASCADE,
  category TEXT NOT NULL CHECK (category IN ('carne','peixe','vegan')), name TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0);
CREATE INDEX idx_dishes_menu ON dishes(menu_id);
CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  meal_date TEXT NOT NULL, dish_id INTEGER REFERENCES dishes(id) ON DELETE SET NULL, category TEXT NOT NULL,
  dish_name TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, confirmed_at TEXT,
  email_status TEXT NOT NULL DEFAULT 'pendente', email_error TEXT NOT NULL DEFAULT '', UNIQUE (user_id, meal_date));
CREATE INDEX idx_orders_date ON orders(meal_date);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE email_recipients (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL UNIQUE COLLATE NOCASE, receive_orders INTEGER NOT NULL DEFAULT 1,
  receive_reports INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
"""


def check(cond, msg):
    print(("  OK   " if cond else "  FALHA ") + msg)
    if not cond:
        raise SystemExit(1)


def snapshot(path: Path) -> dict:
    conn = sqlite3.connect(path)
    try:
        return {
            "users": conn.execute("SELECT id, name, email, password_hash, role, company FROM users ORDER BY id").fetchall(),
            "menus": conn.execute("SELECT id, meal_date, notes FROM menus ORDER BY id").fetchall(),
            "dishes": conn.execute("SELECT id, menu_id, category, name FROM dishes ORDER BY id").fetchall(),
            "orders": conn.execute("SELECT id, user_id, meal_date, dish_id, dish_name, confirmed_at FROM orders ORDER BY id").fetchall(),
            "settings": conn.execute("SELECT key, value FROM settings ORDER BY key").fetchall(),
            "recipients": conn.execute("SELECT email FROM email_recipients ORDER BY id").fetchall(),
        }
    finally:
        conn.close()


def main():
    work = Path(tempfile.mkdtemp(prefix="refeitorio-migracao-"))
    os.environ.update({"DATA_DIR": str(work), "SECRET_KEY": "teste"})
    db_path = work / "refeitorio.db"

    print("Base de dados da versão anterior")
    conn = sqlite3.connect(db_path)
    conn.executescript(OLD_SCHEMA)
    conn.execute("PRAGMA foreign_keys = ON")
    now = "2026-12-01T10:00:00+00:00"
    for i, (name, role) in enumerate([("Ana", "user"), ("Rui", "kitchen"), ("Marta", "sysadmin")], start=1):
        conn.execute("INSERT INTO users (name, email, password_hash, created_at, role, company) VALUES (?,?,?,?,?,?)",
                     (name, f"{name.lower()}@exemplo.pt", f"hash-{i}", now, role, "Showreel"))
    for day in ("2026-12-02", "2026-12-03", "2026-12-04"):
        mid = conn.execute("INSERT INTO menus (meal_date, notes, created_at, updated_at) VALUES (?,?,?,?)",
                           (day, "Sopa", now, now)).lastrowid
        for cat, dish in (("carne", "Bife"), ("peixe", "Bacalhau"), ("vegan", "Caril")):
            conn.execute("INSERT INTO dishes (menu_id, category, name) VALUES (?,?,?)", (mid, cat, f"{dish} {day}"))
    conn.execute("INSERT INTO orders (user_id, meal_date, dish_id, category, dish_name, created_at, updated_at, confirmed_at) "
                 "VALUES (1, '2026-12-03', 5, 'peixe', 'Bacalhau 2026-12-03', ?, ?, ?)", (now, now, now))
    conn.execute("INSERT INTO orders (user_id, meal_date, dish_id, category, dish_name, created_at, updated_at) "
                 "VALUES (3, '2026-12-04', 7, 'carne', 'Bife 2026-12-04', ?, ?)", (now, now))
    conn.execute("INSERT INTO settings (key, value) VALUES ('smtp_host', 'smtp.exemplo.pt'), ('auto_print_list', '0')")
    conn.execute("INSERT INTO email_recipients (email, created_at) VALUES ('cozinha@exemplo.pt', ?)", (now,))
    conn.commit()
    conn.close()
    before = snapshot(db_path)
    print(f"  {len(before['users'])} contas, {len(before['menus'])} ementas, {len(before['dishes'])} pratos, "
          f"{len(before['orders'])} reservas")

    print("Atualização (arranque da versão nova)")
    from server import db
    db.init()
    db.init()  # arrancar de novo não muda nada
    after = snapshot(db_path)
    for key in before:
        check(after[key] == before[key], f"{key}: tudo igual depois de atualizar")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    check(conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION, "versão da base de dados atualizada")
    check(conn.execute("PRAGMA foreign_key_check").fetchall() == [], "ligações entre tabelas íntegras")
    check(conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "base de dados íntegra")
    conn.execute("INSERT INTO dishes (menu_id, category, name) VALUES (1, 'dieta', 'Peixe cozido')")
    check(True, "já aceita pratos de Dieta")
    conn.execute("DELETE FROM dishes WHERE id = 5")
    check(conn.execute("SELECT dish_id, dish_name FROM orders WHERE id = 1").fetchone() == (None, "Bacalhau 2026-12-03"),
          "reservas continuam ligadas aos pratos (e guardam o nome do prato)")
    conn.rollback()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    check("avatar_emoji" in cols, "coluna do emoji de perfil acrescentada")
    check("kind" in {r[1] for r in conn.execute("PRAGMA table_info(dishes)")}
          and "dish_kind" in {r[1] for r in conn.execute("PRAGMA table_info(orders)")},
          "separadores de carne vermelha/branca acrescentados (pratos e reservas)")
    check("can_invite" in cols and conn.execute("SELECT COUNT(*) FROM users WHERE can_invite = 0").fetchone()[0] == 3,
          "convites: coluna acrescentada e desligada por omissão em todas as contas")
    check(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'guest_orders'").fetchone() is not None,
          "tabela dos convidados criada")
    check("company" in {r[1] for r in conn.execute("PRAGMA table_info(guest_orders)")}, "convidados com empresa própria")
    check(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'user_avatars'").fetchone() is not None,
          "tabela das fotografias de perfil criada")
    conn.close()

    backups = list((work / "backups").glob("refeitorio-*-atualizacao-*.db"))
    check(len(backups) == 1, "uma cópia de segurança feita antes de atualizar (e só uma)")
    check(snapshot(backups[0]) == before, "a cópia de segurança tem os dados da versão anterior")
    print("\nAtualização sem perda de dados: todos os testes passaram.")


if __name__ == "__main__":
    main()
