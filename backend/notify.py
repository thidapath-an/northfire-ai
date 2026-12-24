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
    # Everyone starts as a field officer and can use the field app straight away
    # (set AUTO_APPROVE=none to review every account by hand). A researcher request stays
    # open until an admin raises the role in "Manage users".
    if not profile["approved"] and C.AUTO_APPROVE != "none":
        supa.update("profiles", {"id": f"eq.{uid}"}, {"approved": True, "role": "officer"})
        out["approved"] = True
    if uid in _SEEN or profile.get("role") == "admin":
        return out
    _SEEN.add(uid)
    if not (C.SMTP_HOST and C.SMTP_USER and C.SMTP_PASS):
        print("signup e-mail skipped: SMTP_HOST / SMTP_USER / SMTP_PASS not set")
    else:
        want = profile.get("requested_role") or "officer"
        state = ("ขอสิทธิ์นักวิจัย: รอคุณอนุมัติ (ระหว่างนี้ใช้แอปภาคสนามได้)" if want == "researcher"
                 else "เจ้าหน้าที่ภาคสนาม: ใช้งานได้ทันที" if out["approved"] else "รอการอนุมัติ")
        body = (f"มีผู้สมัครใช้ระบบ NorthFire-AI\n\n"
                f"ชื่อ: {profile.get('full_name') or '-'}\nหน่วยงาน: {profile.get('agency') or '-'}\n"
                f"อีเมล: {profile.get('email') or '-'}\nสถานะ: {state}\n\n"
                f"อนุมัติหรือเปลี่ยนสิทธิ์ได้ที่เมนู จัดการผู้ใช้ {C.APP_URL or ''}\n")
        try:
            to = admin_emails()
            if to:
                threading.Thread(target=_send, args=(to, f"[NorthFire-AI] {'ขอสิทธิ์นักวิจัย' if want == 'researcher' else 'ผู้สมัครใหม่'}: {profile.get('full_name') or profile.get('email')}", body),
                                 daemon=True).start()
        except Exception as e:  # noqa: BLE001
            print("signup e-mail not sent:", e)
    return out


# ---------------------------------------------------------------- daily review digest
# Field records wait for a researcher (or admin) to approve them. Approval is not urgent: analyses
# run in batches, so one summary a day (08:00, Cloud Scheduler) is enough and does not train people
# to ignore mail. Each researcher gets only the provinces assigned to them, never their own records.
# The admin gets the whole picture plus what nobody can review (no researcher assigned, no province)
# and anything waiting longer than STALE_DAYS.
STALE_DAYS = 3


def build_digests(pending: list[dict], researchers: list[dict], provmap: dict, admins: list[str],
                  now=None) -> list[dict]:
    """Pure function (tested): returns [{"to": [...], "subject": str, "body": str}, ...]."""
    import pandas as pd
    now = pd.Timestamp(now or pd.Timestamp.now(tz="UTC"))
    if not pending:
        return []
    df = pd.DataFrame(pending)
    df["created"] = pd.to_datetime(df["created_at"], utc=True, errors="coerce")
    df["age_d"] = (now - df["created"]).dt.total_seconds() / 86400
    df["province"] = df["province"].fillna("")
    th = {"Chiang Mai": "เชียงใหม่", "Chiang Rai": "เชียงราย", "Lampang": "ลำปาง", "Lamphun": "ลำพูน",
          "Mae Hong Son": "แม่ฮ่องสอน", "Nan": "น่าน", "Phayao": "พะเยา", "Phrae": "แพร่", "Uttaradit": "อุตรดิตถ์"}
    link = f"{C.APP_URL}/?fd=1"

    def lines(g):
        out = []
        for p, h in g.groupby("province"):
            new = int((h.age_d <= 1).sum())
            old = int((h.age_d > STALE_DAYS).sum())
            out.append(f"• {th.get(p, p) or 'ไม่ทราบจังหวัด'}: รอตรวจ {len(h)} จุด"
                       + (f" (ใหม่ใน 24 ชม. {new})" if new else "")
                       + (f" · ค้างเกิน {STALE_DAYS} วัน {old}" if old else ""))
        return out

    mails = []
    for r in researchers:
        provs = provmap.get(r["id"], [])
        g = df[df.province.isin(provs) & (df.user_id != r["id"])]
        if g.empty or not r.get("email"):
            continue
        mails.append({"to": [r["email"]],
                      "subject": f"[NorthFire-AI] ข้อมูลภาคสนามรอตรวจ {len(g)} จุด",
                      "body": f"สวัสดีครับ คุณ{r.get('full_name') or ''}\n\nข้อมูลภาคสนามในจังหวัดที่คุณรับผิดชอบรอการตรวจ:\n"
                              + "\n".join(lines(g))
                              + f"\n\nเปิดตรวจได้ที่ เว็บหลัก → ปุ่ม ข้อมูลภาคสนาม → รายการรอตรวจ\n{link}\n\n"
                                "ข้อมูลที่อนุมัติแล้วเท่านั้นที่ระบบใช้ในการวิเคราะห์ (อีเมลนี้ส่งวันละครั้ง เฉพาะวันที่มีรายการรอ)"})
    if admins:
        covered = {p for ps in provmap.values() for p in ps}
        orphan = df[~df.province.isin(covered) | (df.province == "")]
        stale = df[df.age_d > STALE_DAYS]
        body = ("ภาพรวมข้อมูลภาคสนามรอตรวจทั้งระบบ:\n" + "\n".join(lines(df))
                + (f"\n\n⚠️ ไม่มีผู้ตรวจ {len(orphan)} จุด (จังหวัดที่ยังไม่ได้มอบหมายนักวิจัย หรืออยู่นอก 9 จังหวัด): "
                   "มอบหมายได้ที่ จัดการผู้ใช้" if len(orphan) else "")
                + (f"\n⚠️ ค้างเกิน {STALE_DAYS} วัน {len(stale)} จุด" if len(stale) else "")
                + f"\n\n{link}")
        mails.append({"to": admins, "subject": f"[NorthFire-AI] สรุปรายวัน: รอตรวจ {len(df)} จุด", "body": body})
    return mails


def review_digest(send: bool = True) -> dict:
    pending = supa.select("field_plots", {"review_status": "eq.pending", "deleted_at": "is.null",
                                          "select": "id,user_id,province,created_at", "limit": "100000"})
    res = supa.select("profiles", {"role": "eq.researcher", "approved": "eq.true", "select": "id,email,full_name"})
    provmap: dict = {}
    for r in supa.select("user_provinces", {"select": "user_id,province"}):
        provmap.setdefault(r["user_id"], []).append(r["province"])
    mails = build_digests(pending, res, provmap, admin_emails())
    sent = 0
    if send and C.SMTP_HOST and C.SMTP_USER and C.SMTP_PASS:
        for m in mails:
            try:
                _send_now(m["to"], m["subject"], m["body"])
                sent += 1
            except Exception as e:  # noqa: BLE001
                print("digest not sent to", m["to"], repr(e))
    return {"pending": len(pending), "mails": len(mails), "sent": sent,
            "preview": [{"to": m["to"], "subject": m["subject"]} for m in mails]}
