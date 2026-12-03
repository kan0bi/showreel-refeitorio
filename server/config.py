"""Configuração lida das variáveis de ambiente (.env)."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value is not None else default


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "sim", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


APP_NAME = "SHOWREEL REFEITORIO"

# Pastas de dados (montadas como volume no Docker)
DATA_DIR = Path(_env("DATA_DIR", str(BASE_DIR / "data"))).resolve()
DB_PATH = DATA_DIR / "refeitorio.db"
PDF_DIR = DATA_DIR / "pdfs"

# Fuso horário e regras de negócio
TIMEZONE = _env("APP_TIMEZONE", "Europe/Lisbon")
ORDER_DEADLINE_HOUR = _int("ORDER_DEADLINE_HOUR", 18)  # 18h00 do dia anterior

# Perfil Cozinha (Admin)
ADMIN_USER = _env("ADMIN_USER", "cozinha")
ADMIN_PASS = _env("ADMIN_PASS", "")

# Perfil Administração (gestão de contas, emails, listas, testes de impressora)
SYSADMIN_USER = _env("SYSADMIN_USER", "administrador")
SYSADMIN_PASS = _env("SYSADMIN_PASS", "")
# Permite criar as primeiras credenciais de Administração no ecrã de entrada (só enquanto não existir
# nenhuma conta de Administração confirmada). Pôr "false" para desligar por completo.
ADMIN_SETUP_OPEN = _bool("ADMIN_SETUP_OPEN", True)
# Endereço público da app usado nos links de confirmação (ex.: https://refeitorio.empresa.pt).
# Se vazio, usa o endereço com que o pedido chegou ao servidor.
APP_URL = _env("APP_URL").rstrip("/")
VERIFY_HOURS = _int("VERIFY_HOURS", 48)

# SMTP
SMTP_HOST = _env("SMTP_HOST")
SMTP_PORT = _int("SMTP_PORT", 587)
SMTP_USER = _env("SMTP_USER")
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_SECURE = _bool("SMTP_SECURE", False)       # true = SSL/TLS direto (porta 465)
SMTP_STARTTLS = _bool("SMTP_STARTTLS", True)    # usado quando SMTP_SECURE=false
SMTP_FROM = _env("SMTP_FROM") or SMTP_USER
SMTP_TIMEOUT = _int("SMTP_TIMEOUT", 20)
KITCHEN_EMAIL = _env("KITCHEN_EMAIL")

# Sessões
SESSION_DAYS = _int("SESSION_DAYS", 30)
COOKIE_SECURE = _bool("COOKIE_SECURE", False)

# Modo de demonstração (apenas para a fotografia automática do ecrã)
DEMO_MODE = _bool("SHOWREEL_DEMO", False)


def _load_secret() -> str:
    value = _env("SECRET_KEY")
    if value:
        return value
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    key_file = DATA_DIR / "secret.key"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(48)
    key_file.write_text(value, encoding="utf-8")
    return value


SECRET_KEY = _load_secret()


def smtp_configured() -> bool:
    return bool(SMTP_HOST and KITCHEN_EMAIL)
