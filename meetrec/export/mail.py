"""Envoi automatique du compte rendu par e-mail (Gmail, mot de passe d'application)."""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465


class MailError(RuntimeError):
    pass


def build_message(address: str, subject: str, body: str, attachments: list[Path]) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = address
    msg["To"] = address
    msg["Subject"] = subject
    msg.set_content(body)
    for path in attachments:
        if not path.is_file():
            continue
        if path.suffix == ".docx":
            kind = ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document")
        else:
            kind = ("text", "markdown")
        msg.add_attachment(path.read_bytes(), maintype=kind[0], subtype=kind[1], filename=path.name)
    return msg


def send_report(address: str, app_password: str, subject: str, body: str, attachments: list[Path]) -> None:
    """Envoie le compte rendu à `address` depuis ce même compte Gmail."""
    if not address or "@" not in address:
        raise MailError("Adresse Gmail manquante (Réglages → E-mail).")
    if not app_password:
        raise MailError("Mot de passe d'application Gmail manquant (Réglages → E-mail).")
    msg = build_message(address, subject, body, attachments)
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ssl.create_default_context(), timeout=60) as smtp:
            smtp.login(address, app_password.replace(" ", ""))
            smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise MailError("Gmail refuse la connexion : vérifiez le mot de passe d'application.") from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"Envoi de l'e-mail impossible : {exc}") from exc
