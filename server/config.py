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


APP_NAME = "Grupo Nova Imagem Refeitório"
from .version import __version__ as APP_VERSION  # noqa: E402

# Pastas de dados (montadas como volume no Docker)
DATA_DIR = Path(_env("DATA_DIR", str(BASE_DIR / "data"))).resolve()
DB_PATH = DATA_DIR / "refeitorio.db"
PDF_DIR = DATA_DIR / "pdfs"

# Fuso horário e regras de negócio
TIMEZONE = _env("APP_TIMEZONE", "Europe/Lisbon")
# Hora limite dos pedidos: 16h00 do dia útil anterior ao almoço (ex.: almoço de segunda → sexta às 16h00).
# Notas: a antiga variável ORDER_DEADLINE_HOUR (18h00) deixou de ser usada; os valores antigos no .env
# (14:30, 15:00 ou 15:30) são atualizados para 16:00 pelo instalador quando se instala uma versão nova.
def _clock(name: str, default: tuple[int, int]) -> tuple[int, int]:
    raw = _env(name, f"{default[0]}:{default[1]:02d}").replace("h", ":")
    try:
        hour, minute = (int(x) for x in (raw.split(":") + ["0"])[:2])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except ValueError:
        pass
    return default


ORDER_DEADLINE_HOUR, ORDER_DEADLINE_MINUTE = _clock("ORDER_DEADLINE_TIME", (16, 0))
ORDER_DEADLINE_LABEL = f"{ORDER_DEADLINE_HOUR}h{ORDER_DEADLINE_MINUTE:02d}"
# Hora da impressão automática da lista de pedidos (no mesmo dia em que os pedidos fecham).
# Por omissão 17h00: os pedidos fecham às 16h00, a lista segue logo por email e sai na impressora às 17h00.
# Se for mais cedo do que o prazo, imprime-se na hora do prazo.
AUTO_PRINT_HOUR, AUTO_PRINT_MINUTE = _clock("AUTO_PRINT_TIME", (17, 0))
if (AUTO_PRINT_HOUR, AUTO_PRINT_MINUTE) < (ORDER_DEADLINE_HOUR, ORDER_DEADLINE_MINUTE):
    AUTO_PRINT_HOUR, AUTO_PRINT_MINUTE = ORDER_DEADLINE_HOUR, ORDER_DEADLINE_MINUTE
AUTO_PRINT_LABEL = f"{AUTO_PRINT_HOUR}h{AUTO_PRINT_MINUTE:02d}"
# Convites no próprio dia (fora do prazo normal): até esta hora, «Sem escolha» — o que houver na cozinha
SAME_DAY_GUESTS_HOUR, SAME_DAY_GUESTS_MINUTE = _clock("SAME_DAY_GUESTS_TIME", (16, 0))
SAME_DAY_GUESTS_LABEL = f"{SAME_DAY_GUESTS_HOUR}h{SAME_DAY_GUESTS_MINUTE:02d}"
# Jantares de convidados (sem escolha): marcam-se até esta hora do próprio dia
DINNER_GUESTS_HOUR, DINNER_GUESTS_MINUTE = _clock("DINNER_GUESTS_TIME", (16, 0))
DINNER_GUESTS_LABEL = f"{DINNER_GUESTS_HOUR}h{DINNER_GUESTS_MINUTE:02d}"
# true = o prazo é sempre num dia útil (segunda a sexta); false = simplesmente o dia anterior
DEADLINE_WEEKDAYS_ONLY = _bool("DEADLINE_WEEKDAYS_ONLY", True)
# Envio automático da lista de pedidos à cozinha quando o prazo fecha
AUTO_ORDERS_LIST = _bool("AUTO_ORDERS_LIST", True)

# Empresas a que os colaboradores podem pertencer
COMPANIES = ("Nova Imagem", "Showreel", "Light Film", "Contracampo", "Outro")

# Perfil Cozinha (Admin)
ADMIN_USER = _env("ADMIN_USER", "cozinha")
ADMIN_PASS = _env("ADMIN_PASS", "")

# Perfil Administração (gestão de contas, emails, listas, testes de impressora)
SYSADMIN_USER = _env("SYSADMIN_USER", "administrador")
SYSADMIN_PASS = _env("SYSADMIN_PASS", "")
# Credenciais iniciais: se SYSADMIN_PASS estiver vazio, o servidor gera uma palavra-passe inicial
# (data/credenciais-iniciais.txt). Servem só até existir uma conta de Administração confirmada por email.
# (Opcional) permitir criar credenciais no ecrã de entrada sem iniciar sessão — desligado por segurança.
# Nota: a antiga variável ADMIN_SETUP_OPEN deixou de ser usada.
ADMIN_SETUP_OPEN = _bool("ADMIN_PUBLIC_SIGNUP", False)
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
