"""What happens right after someone signs up: optional auto-approval and an e-mail to the admins."""
from __future__ import annotations

import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import formataddr

import config as C
import supa

_SEEN: set = set()


def admin_emails() -> list[str]:
    if C.ADMIN_EMAILS:
        return C.ADMIN_EMAILS
    rows = supa.select("profiles", {"role": "eq.admin", "approved": "eq.true", "select": "email"})
    return [r["email"] for r in rows if r.get("email")]


def _send(to: list[str], subject: str, body: str):
    try:
        _send_now(to, subject, body)
        print("signup e-mail sent to", ", ".join(to))
    except Exception as e:  # noqa: BLE001
        print("signup e-mail not sent:", repr(e))


def _send_now(to: list[str], subject: str, body: str):
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, formataddr(("NorthFire-AI", C.SMTP_USER)), ", ".join(to)
    msg.set_content(body)
    with smtplib.SMTP_SSL(C.SMTP_HOST, C.SMTP_PORT, context=ssl.create_default_context(), timeout=20) as s:
        s.login(C.SMTP_USER, C.SMTP_PASS)
        s.send_message(msg)


def on_signup(profile: dict) -> dict:
    """Called once per new account (from the sign-in screen). Returns the profile after any change."""
    uid = profile["id"]
    out = dict(profile)
    if not profile["approved"] and C.AUTO_APPROVE == "officer":
        supa.update("profiles", {"id": f"eq.{uid}"}, {"approved": True})
        out["approved"] = True
    if uid in _SEEN or profile.get("role") == "admin":
        return out
    _SEEN.add(uid)
    if not (C.SMTP_HOST and C.SMTP_USER and C.SMTP_PASS):
        print("signup e-mail skipped: SMTP_HOST / SMTP_USER / SMTP_PASS not set")
    else:
        state = "อนุมัติอัตโนมัติเป็นเจ้าหน้าที่ภาคสนามแล้ว" if out["approved"] else "รอการอนุมัติ"
        body = (f"มีผู้สมัครใช้ระบบ NorthFire-AI\n\n"
                f"ชื่อ: {profile.get('full_name') or '-'}\nหน่วยงาน: {profile.get('agency') or '-'}\n"
                f"อีเมล: {profile.get('email') or '-'}\nสถานะ: {state}\n\n"
                f"อนุมัติหรือเปลี่ยนสิทธิ์ได้ที่เมนู 👥 ผู้ใช้ {C.APP_URL or ''}\n")
        try:
            to = admin_emails()
            if to:
                threading.Thread(target=_send, args=(to, f"[NorthFire-AI] ผู้สมัครใหม่: {profile.get('full_name') or profile.get('email')}", body),
                                 daemon=True).start()
        except Exception as e:  # noqa: BLE001
            print("signup e-mail not sent:", e)
    return out
