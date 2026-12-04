"""Envio de email por SMTP (conta definida na Administração ou no .env)."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from . import config, settings

log = logging.getLogger("refeitorio.mail")


class MailError(Exception):
    pass


def send(subject: str, body: str, attachments: list[tuple[str, bytes]] | None = None,
         to: list[str] | str | None = None, kind: str = "orders",
         smtp: settings.MailSettings | None = None) -> list[str]:
    """Envia um email e devolve a lista de destinatários. Lança MailError com mensagem clara."""
    s = smtp or settings.mail()
    if isinstance(to, str):
        to = [to]
    recipients = [r for r in (to or settings.recipients(kind)) if r]
    if not s.host:
        raise MailError("Conta de envio (SMTP) não configurada. Configure-a em Administração → Contas de email.")
    if not recipients:
        raise MailError("Não há contas de email de destino. Adicione-as em Administração → Contas de email.")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Grupo Nova Imagem Refeitório", s.sender or recipients[0]))
    msg["To"] = ", ".join(recipients)
    msg["Message-ID"] = make_msgid(domain="refeitorio.local")
    msg.set_content(body)
    for filename, data in attachments or []:
        if filename.endswith(".csv"):
            msg.add_attachment(data.decode("utf-8-sig"), subtype="csv", filename=filename)
        else:
            msg.add_attachment(data, maintype="application", subtype="pdf", filename=filename)

    context = ssl.create_default_context()
    try:
        if s.secure:
            server = smtplib.SMTP_SSL(s.host, s.port, timeout=config.SMTP_TIMEOUT, context=context)
        else:
            server = smtplib.SMTP(s.host, s.port, timeout=config.SMTP_TIMEOUT)
        with server:
            server.ehlo()
            if not s.secure and s.starttls and server.has_extn("starttls"):
                server.starttls(context=context)
                server.ehlo()
            if s.user:
                server.login(s.user, s.password)
            server.send_message(msg)
        log.info("Email enviado para %s: %s", ", ".join(recipients), subject)
        return recipients
    except smtplib.SMTPAuthenticationError as exc:
        raise MailError("Autenticação SMTP recusada: verifique o utilizador e a palavra-passe da conta de envio.") from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"Falha no envio SMTP: {exc}") from exc
