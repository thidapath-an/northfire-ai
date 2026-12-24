"""Settings from environment variables (Cloud Run: --set-env-vars / --set-secrets)."""
import os

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
# new-style keys (sb_publishable_… / sb_secret_…) or legacy anon / service_role keys
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_PUBLISHABLE_KEY") or os.environ.get("SUPABASE_ANON_KEY", "")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_KEY", "")  # server only
GEE_PROJECT = os.environ.get("GEE_PROJECT", "")
ENABLED = bool(SUPABASE_URL and SUPABASE_ANON_KEY and SUPABASE_SERVICE_KEY)

# show "Continue with Google" only after the Google provider is enabled in Supabase
AUTH_GOOGLE = os.environ.get("AUTH_GOOGLE", "").lower() in ("1", "true", "yes")

# new sign-ups: "" = wait for admin approval, "officer" = approved at once as field officer (field app only)
AUTO_APPROVE = os.environ.get("AUTO_APPROVE", "").strip().lower()
# e-mail to admins when someone signs up (Gmail: smtp.gmail.com, port 465, an App Password)
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "465") or 465)
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
ADMIN_EMAILS = [e.strip() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()]
APP_URL = (os.environ.get("APP_URL", "").strip() or "https://northfire-234992186996.asia-southeast3.run.app").rstrip("/")
CRON_TOKEN = os.environ.get("CRON_TOKEN", "").strip()       # Cloud Scheduler sends it in X-Cron-Token


def problems() -> list[str]:
    """Typical set-up mistakes, reported to the sign-in screen instead of failing silently."""
    out = []
    if SUPABASE_URL and not (SUPABASE_URL.startswith("https://") and SUPABASE_URL.endswith(".supabase.co")):
        out.append("SUPABASE_URL must be https://<project-ref>.supabase.co (not the Cloud Run URL)")
    for name, v in (("publishable/anon key", SUPABASE_ANON_KEY), ("secret/service key", SUPABASE_SERVICE_KEY)):
        if v and (not v.isascii() or any(c in v for c in "<> ") or "..." in v):
            out.append(f"Supabase {name} contains sample text or invalid characters")
    return out
