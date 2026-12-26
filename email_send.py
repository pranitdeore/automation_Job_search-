from __future__ import annotations

import mimetypes
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from db import BASE_DIR, load_config

load_dotenv(BASE_DIR / ".env")


def send_via_smtp(excel_path: str, body_md_path: str, subject: str, recipients: list[str] | None = None) -> dict[str, Any]:
    cfg = load_config()
    host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    raw_port = (os.getenv("SMTP_PORT") or "465").strip()
    port = int(raw_port) if raw_port.isdigit() else 465
    user = os.getenv("SMTP_USER", "").strip().strip('"').strip("'")
    if user.upper().startswith("SMTP_USER="):
        user = user.split("=", 1)[1].strip()
    password = os.getenv("SMTP_APP_PASSWORD", "").strip().strip('"').strip("'")
    if password.upper().startswith("SMTP_APP_PASSWORD="):
        password = password.split("=", 1)[1].strip()
    password = password.replace(" ", "").replace("\n", "").replace("\r", "")
    to_list = recipients or cfg.get("email", {}).get("recipients", [])

    if not user or not password:
        return {
            "sent": False,
            "reason": "SMTP_USER or SMTP_APP_PASSWORD missing in .env; use Gmail Drafts via the gmail plugin instead.",
        }
    if not to_list:
        return {"sent": False, "reason": "No recipient email addresses configured."}

    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = ", ".join(to_list)
    msg["Subject"] = subject

    body_text = Path(body_md_path).read_text(encoding="utf-8")
    msg.set_content(body_text)

    attachment = Path(excel_path)
    mime_type, _ = mimetypes.guess_type(attachment.name)
    maintype, subtype = (mime_type or "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").split("/", 1)
    msg.add_attachment(
        attachment.read_bytes(),
        maintype=maintype,
        subtype=subtype,
        filename=attachment.name,
    )

    last_err: Exception | None = None
    for try_port in ([port] if port in (465, 587) else [port]) + ([587] if port == 465 else []):
        try:
            with (
                smtplib.SMTP_SSL(host, try_port, timeout=20)
                if try_port == 465
                else smtplib.SMTP(host, try_port, timeout=20)
            ) as smtp:
                if try_port != 465:
                    smtp.ehlo()
                    smtp.starttls()
                    smtp.ehlo()
                smtp.login(user, password)
                smtp.send_message(msg)
            return {
                "sent": True,
                "recipients": to_list,
                "attachment": str(attachment),
                "port_used": try_port,
            }
        except Exception as exc:
            last_err = exc

    raise RuntimeError(
        f"SMTP send failed for user='{user}' (pass_len={len(password)}, host={host}): {type(last_err).__name__}: {last_err}"
    )
