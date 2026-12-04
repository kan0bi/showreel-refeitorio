"""Confirmação por email das contas de Administração e das contas da cozinha."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta

from fastapi import Request

from . import config, db, mailer, timeutil


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def base_url(request: Request) -> str:
    return config.APP_URL or str(request.base_url).rstrip("/")


def new_token(user_id: int) -> str:
    """Marca a conta como «por confirmar» e devolve um código novo (o anterior deixa de valer)."""
    token = secrets.token_urlsafe(32)
    expires = (timeutil.now() + timedelta(hours=config.VERIFY_HOURS)).isoformat(timespec="seconds")
    with db.session() as conn:
        conn.execute("UPDATE users SET email_verified = 0, verify_token = ?, verify_expires = ? WHERE id = ?",
                     (_hash(token), expires, user_id))
    return token


def send(request: Request, user_id: int) -> dict:
    """Envia o email de confirmação. Em modo de teste não envia: devolve o link para usar no browser.
    Lança mailer.MailError se o envio falhar."""
    with db.session() as conn:
        user = conn.execute("SELECT id, name, email, role FROM users WHERE id = ?", (user_id,)).fetchone()
    token = new_token(user_id)
    link = f"{base_url(request)}/confirmar-email?token={token}"
    if config.DEMO_MODE:
        return {"sent": False, "link": link,
                "message": f"Modo de teste: os emails não são enviados. Abra o link de confirmação para ativar {user['email']}."}
    kind = "da cozinha" if user["role"] == "kitchen" else "de Administração"
    mailer.send(
        subject=f"[Refeitório] Confirme a sua conta {kind}",
        body=(f"Olá {user['name']},\n\n"
              f"Foi criada uma conta {kind} do Grupo Nova Imagem Refeitório para este email.\n"
              "Para a ativar, abra o link abaixo:\n\n"
              f"{link}\n\n"
              f"O link é válido durante {config.VERIFY_HOURS} horas. "
              "Se não pediu esta conta, ignore este email — a conta não fica ativa.\n\n— Grupo Nova Imagem Refeitório"),
        to=user["email"],
    )
    return {"sent": True, "link": None,
            "message": f"Enviámos um email de confirmação para {user['email']}. Abra o link para ativar a conta."}


def confirm(token: str) -> tuple[bool, str, str]:
    """Devolve (confirmado, mensagem, tipo de conta)."""
    if not token:
        return False, "Link de confirmação incompleto.", ""
    with db.session() as conn:
        user = conn.execute("SELECT id, name, email, role, verify_expires, email_verified FROM users WHERE verify_token = ?",
                            (_hash(token),)).fetchone()
        if not user:
            return False, "Este link de confirmação não é válido ou já foi usado.", ""
        if user["verify_expires"] and datetime.fromisoformat(user["verify_expires"]) < timeutil.now():
            return False, ("Este link de confirmação expirou. Peça um novo no ecrã de entrada "
                           "(ou à Administração)."), user["role"]
        conn.execute("UPDATE users SET email_verified = 1, verify_token = '', verify_expires = '' WHERE id = ?",
                     (user["id"],))
    if user["role"] == "sysadmin":
        disable_initial()  # a partir daqui as credenciais iniciais deixam de funcionar
        return True, (f"Email {user['email']} confirmado. A sua conta de Administração está ativa — entre com o email "
                      "e a palavra-passe. As credenciais iniciais foram desativadas."), "sysadmin"
    if user["role"] == "kitchen":
        return True, (f"Email {user['email']} confirmado. A sua conta da cozinha está ativa — entre em "
                      "«Acesso da cozinha» com o email e a palavra-passe."), "kitchen"
    return True, f"Email {user['email']} confirmado.", user["role"]


def has_confirmed_admin() -> bool:
    with db.session() as conn:
        return bool(conn.execute(
            "SELECT 1 FROM users WHERE role = 'sysadmin' AND email_verified = 1 AND active = 1").fetchone())


def setup_open() -> bool:
    """(Opcional, desligado por omissão) criar credenciais no ecrã de entrada sem iniciar sessão."""
    return config.ADMIN_SETUP_OPEN and not has_confirmed_admin()


# =========================================================================== credenciais iniciais
# Servem só para entrar a primeira vez e criar a conta de Administração verdadeira (confirmada por email).
# Assim que existir uma conta de Administração confirmada, deixam de funcionar para sempre
# (para as voltar a ter, no servidor:  python main.py --repor-admin).

INITIAL_FILE_NAME = "credenciais-iniciais.txt"


def _initial_file():
    return config.DATA_DIR / INITIAL_FILE_NAME


def _setting(key: str) -> str:
    with db.session() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else ""


def _set_setting(key: str, value: str | None) -> None:
    with db.session() as conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def initial_active() -> bool:
    if _setting("initial_admin_disabled") == "1":
        return False
    return _setting("initial_admin_force") == "1" or not has_confirmed_admin()


def _write_initial_file(user: str, password: str) -> None:
    path = _initial_file()
    path.write_text(
        "Grupo Nova Imagem Refeitório — credenciais iniciais de Administração\n"
        "=============================================================\n"
        f"Utilizador:    {user}\n"
        f"Palavra-passe: {password}\n\n"
        "Use-as em «Administração» só para criar a sua conta de Administração (Contas → tipo Administração).\n"
        "Depois de essa conta confirmar o email, estas credenciais deixam de funcionar e este ficheiro é apagado.\n",
        encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def ensure_initial() -> tuple[str, str] | None:
    """No arranque: se ainda não há Administração confirmada, garante que existem credenciais iniciais.
    Devolve (utilizador, palavra-passe) quando acabou de as gerar."""
    from . import security
    if not initial_active():
        _initial_file().unlink(missing_ok=True)
        return None
    if config.SYSADMIN_PASS or _setting("initial_admin_hash"):
        return None
    password = "-".join(secrets.token_hex(2) for _ in range(4))  # ex.: 3f9a-0c1e-77b2-d4e5
    _set_setting("initial_admin_hash", security.hash_password(password))
    _write_initial_file(config.SYSADMIN_USER, password)
    return config.SYSADMIN_USER, password


def check_initial(username: str, password: str) -> bool:
    from . import security
    import hmac
    if not initial_active() or not hmac.compare_digest(username.strip().encode(), config.SYSADMIN_USER.encode()):
        return False
    if config.SYSADMIN_PASS and hmac.compare_digest(password.encode(), config.SYSADMIN_PASS.encode()):
        return True
    stored = _setting("initial_admin_hash")
    return bool(stored) and security.verify_password(password, stored)


def disable_initial() -> None:
    _set_setting("initial_admin_disabled", "1")
    _set_setting("initial_admin_force", None)
    _set_setting("initial_admin_hash", None)
    _initial_file().unlink(missing_ok=True)


def reset_initial() -> tuple[str, str]:
    """Recuperação: volta a ativar credenciais iniciais novas (ex.: perdeu o acesso de Administração)."""
    from . import security
    password = "-".join(secrets.token_hex(2) for _ in range(4))
    _set_setting("initial_admin_disabled", None)
    _set_setting("initial_admin_hash", security.hash_password(password))
    _set_setting("initial_admin_force", "1")  # válidas mesmo que já existam contas confirmadas
    _write_initial_file(config.SYSADMIN_USER, password)
    return config.SYSADMIN_USER, password
