"""Settings from environment variables (Cloud Run: --set-env-vars / --set-secrets)."""
import os

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
# new-style keys (sb_publishable_… / sb_secret_…) or legacy anon / service_role keys
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_PUBLISHABLE_KEY") or os.environ.get("SUPABASE_ANON_KEY", "")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_KEY", "")  # server only
GEE_PROJECT = os.environ.get("GEE_PROJECT", "")
ENABLED = bool(SUPABASE_URL and SUPABASE_ANON_KEY and SUPABASE_SERVICE_KEY)
