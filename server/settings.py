"""Definições de email efetivas: o que a Administração gravou na app, ou então o .env."""
from __future__ import annotations

from dataclasses import dataclass

from . import config, db

SMTP_KEYS = ("smtp_host", "smtp_port", "smtp_user", "smtp_pass", "smtp_secure", "smtp_starttls", "smtp_from")


def _bool(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "sim", "on")


@dataclass
class MailSettings:
    host: str
    port: int
    user: str
    password: str
    secure: bool
    starttls: bool
    sender: str
    source: str  # "app" (definido na Administração) ou "env" (.env)


def get_raw() -> dict[str, str]:
    with db.session() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


def save(values: dict[str, str]) -> None:
    with db.session() as conn:
        for key, value in values.items():
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))


def clear_smtp() -> None:
    with db.session() as conn:
        conn.execute(f"DELETE FROM settings WHERE key IN ({','.join('?' * len(SMTP_KEYS))})", SMTP_KEYS)


def mail() -> MailSettings:
    raw = get_raw()
    if raw.get("smtp_host"):
        try:
            port = int(raw.get("smtp_port") or 587)
        except ValueError:
            port = 587
        return MailSettings(
            host=raw["smtp_host"], port=port, user=raw.get("smtp_user", ""),
            password=raw.get("smtp_pass", ""), secure=_bool(raw.get("smtp_secure", "false")),
            starttls=_bool(raw.get("smtp_starttls", "true")),
            sender=raw.get("smtp_from") or raw.get("smtp_user", ""), source="app",
        )
    return MailSettings(
        host=config.SMTP_HOST, port=config.SMTP_PORT, user=config.SMTP_USER, password=config.SMTP_PASS,
        secure=config.SMTP_SECURE, starttls=config.SMTP_STARTTLS, sender=config.SMTP_FROM, source="env",
    )


def recipients(kind: str) -> list[str]:
    """kind = 'orders' (PDF de cada pedido) ou 'reports' (relatórios/listas)."""
    column = "receive_orders" if kind == "orders" else "receive_reports"
    with db.session() as conn:
        total = conn.execute("SELECT COUNT(*) FROM email_recipients").fetchone()[0]
        if total:
            rows = conn.execute(f"SELECT email FROM email_recipients WHERE active = 1 AND {column} = 1 "
                                "ORDER BY id").fetchall()
            return [r["email"] for r in rows]
    return [e.strip() for e in config.KITCHEN_EMAIL.split(",") if e.strip()]


def configured(kind: str = "orders") -> bool:
    return bool(mail().host and recipients(kind))
