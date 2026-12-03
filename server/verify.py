"""Confirmação por email das contas de Administração."""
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
        user = conn.execute("SELECT id, name, email FROM users WHERE id = ?", (user_id,)).fetchone()
    token = new_token(user_id)
    link = f"{base_url(request)}/confirmar-email?token={token}"
    if config.DEMO_MODE:
        return {"sent": False, "link": link,
                "message": f"Modo de teste: os emails não são enviados. Abra o link de confirmação para ativar {user['email']}."}
    mailer.send(
        subject="[Refeitório] Confirme as suas credenciais de Administração",
        body=(f"Olá {user['name']},\n\n"
              "Foram criadas credenciais de Administração do SHOWREEL REFEITORIO para este email.\n"
              "Para as ativar, abra o link abaixo:\n\n"
              f"{link}\n\n"
              f"O link é válido durante {config.VERIFY_HOURS} horas. "
              "Se não pediu esta conta, ignore este email — a conta não fica ativa.\n\n— SHOWREEL REFEITORIO"),
        to=user["email"],
    )
    return {"sent": True, "link": None,
            "message": f"Enviámos um email de confirmação para {user['email']}. Abra o link para ativar a conta."}


def confirm(token: str) -> tuple[bool, str]:
    if not token:
        return False, "Link de confirmação incompleto."
    with db.session() as conn:
        user = conn.execute("SELECT id, name, email, verify_expires, email_verified FROM users WHERE verify_token = ?",
                            (_hash(token),)).fetchone()
        if not user:
            return False, "Este link de confirmação não é válido ou já foi usado."
        if user["verify_expires"] and datetime.fromisoformat(user["verify_expires"]) < timeutil.now():
            return False, "Este link de confirmação expirou. Peça um novo no ecrã de Administração."
        conn.execute("UPDATE users SET email_verified = 1, verify_token = '', verify_expires = '' WHERE id = ?",
                     (user["id"],))
    return True, f"Email {user['email']} confirmado. As credenciais de Administração já estão ativas."


def setup_open() -> bool:
    """Pode-se criar credenciais no ecrã de entrada enquanto não existir Administração confirmada."""
    if not config.ADMIN_SETUP_OPEN:
        return False
    with db.session() as conn:
        return not conn.execute(
            "SELECT 1 FROM users WHERE role = 'sysadmin' AND email_verified = 1 AND active = 1").fetchone()
