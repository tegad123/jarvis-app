"""Configuration for the Jarvis app backend.

Secrets live in ~/.hermes/.env and are read HERE rather than injected via
systemd's EnvironmentFile=. Two reasons:

  * that file is ~24KB of mixed-provenance values, some quoted, some with
    characters systemd's parser treats specially — one bad line would take the
    unit down at start;
  * `systemctl show` prints a unit's Environment= block, so EnvironmentFile
    secrets are one command away from any operator's scrollback.

Real environment variables still win over the file, so a deploy can override
anything without editing it.
"""

import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

HERMES_HOME = Path(os.environ.get("HERMES_HOME", "~/.hermes")).expanduser()
ENV_PATH = HERMES_HOME / ".env"

# The skills tree, for _shared/notify.py.
SKILLS_ROOT = Path(
    os.environ.get("JARVIS_SKILLS_ROOT", HERMES_HOME / "skills" / "openclaw-imports")
).expanduser()
SHARED = SKILLS_ROOT / "_shared"


def _parse_env_file(path: Path) -> Dict[str, str]:
    """Minimal KEY=VALUE reader. Ignores blanks, comments and `export` prefixes."""
    out: Dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].lstrip()
                key, sep, value = line.partition("=")
                if not sep:
                    continue
                key = key.strip()
                if not key:
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                out[key] = value
    except FileNotFoundError:
        pass
    except Exception:
        # A malformed .env must not stop the app from booting; the missing-secret
        # check below produces a far clearer error than a parse traceback.
        pass
    return out


_FILE_ENV = _parse_env_file(ENV_PATH)


def get(name: str, default: Optional[str] = None) -> Optional[str]:
    """Process environment first, then ~/.hermes/.env, then the default."""
    value = os.environ.get(name)
    if value is not None and value.strip():
        return value.strip()
    value = _FILE_ENV.get(name)
    if value is not None and value.strip():
        return value.strip()
    return default


def require(name: str) -> str:
    value = get(name)
    if not value:
        raise RuntimeError(
            f"{name} is not set. Add it to {ENV_PATH} (or the environment) "
            f"and restart jarvis-app.service."
        )
    return value


HOST = get("APP_HOST", "127.0.0.1")
PORT = int(get("APP_PORT", "8700"))

# Session cookie lifetime. Short enough that a leaked cookie ages out, long
# enough that the operator is not retyping a 32-char passphrase all day.
SESSION_MAX_AGE = int(get("APP_SESSION_MAX_AGE", str(12 * 60 * 60)))
COOKIE_NAME = get("APP_COOKIE_NAME", "jarvis_session")

# The app is reached over an HTTPS cloudflared hostname, so Secure is correct by
# default. Set APP_COOKIE_SECURE=0 only for a plain-HTTP loopback test.
COOKIE_SECURE = get("APP_COOKIE_SECURE", "1") not in ("0", "false", "no")

def gateway_url() -> str:
    """HERMES_API_URL (env or tenant .env), else runtime gateway.base_url. Never :8642."""
    env = (get("HERMES_API_URL") or "").strip().rstrip("/")
    if env:
        os.environ["HERMES_API_URL"] = env
    try:
        p = str(SHARED)
        if p not in sys.path:
            sys.path.insert(0, p)
        import tenant_config as tc
        return tc.gateway_url()
    except Exception:
        if env:
            return env
        raise RuntimeError(
            "gateway.base_url required unless HERMES_API_URL is set "
            "(never silent :8642)"
        )


# Resolved at import. Empty only if neither env nor runtime can say — callers
# that hit the gateway will fail loudly rather than talk to live :8642.
try:
    GATEWAY_URL = gateway_url()
except Exception:
    GATEWAY_URL = (os.environ.get("HERMES_API_URL") or "").rstrip("/")

# Login throttle. This endpoint is publicly reachable through the tunnel and
# guards a single shared passphrase, so unbounded guessing is not acceptable.
LOGIN_MAX_FAILURES = int(get("APP_LOGIN_MAX_FAILURES", "10"))
LOGIN_WINDOW_SECONDS = int(get("APP_LOGIN_WINDOW_SECONDS", "300"))

# Public origin for OAuth redirect_uri. Scheme + host, no trailing slash.
# Required to START Google login; never guessed from request.base_url.
OAUTH_STATE_COOKIE = get("APP_OAUTH_STATE_COOKIE", "jarvis_oauth_state")
OAUTH_STATE_MAX_AGE = int(get("APP_OAUTH_STATE_MAX_AGE", "600"))


def public_origin() -> Optional[str]:
    """APP_PUBLIC_ORIGIN or None. Missing is a loud refuse, not a guess."""
    raw = get("APP_PUBLIC_ORIGIN")
    if not raw:
        return None
    return raw.rstrip("/")


def oauth_front() -> Optional[str]:
    """APP_OAUTH_FRONT: the front door's origin (https://join.yamin.io). When
    set, Google answers there — one redirect URI for every tenant — and the
    front door sends the browser on to this tenant by the state's slug prefix."""
    raw = (get("APP_OAUTH_FRONT") or "").strip().rstrip("/")
    return raw or None


def tenant_slug() -> str:
    return (get("APP_TENANT_SLUG") or "").strip().lower()


def oauth_redirect_uri() -> Optional[str]:
    front = oauth_front()
    if front:
        return f"{front}/oauth/callback"
    origin = public_origin()
    return f"{origin}/oauth/callback" if origin else None


def oauth_state_prefix() -> str:
    """'<slug>.' when Google answers the front door, else ''."""
    if not oauth_front():
        return ""
    slug = tenant_slug()
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", slug):
        raise RuntimeError("APP_OAUTH_FRONT needs APP_TENANT_SLUG (the front door routes Google's answer by it)")
    return slug + "."


def google_only_in_public() -> bool:
    """APP_SIGNIN=google: requests that came through Cloudflare or the front
    door can only sign in with Google (or Apple, on the phone); the operator
    passphrase stays loopback-only."""
    return (get("APP_SIGNIN") or "").strip().lower() == "google"


def signin_setting_is_legacy_pin() -> bool:
    return (get("APP_SIGNIN") or "").strip().lower() == "pin"


def google_off() -> bool:
    """APP_GOOGLE=off: this tenant has no Google. The sign-in screen does not
    offer it and the pages that would send a browser to Google refuse, so
    nobody lands on Google's error page for an address Google was never told
    about."""
    return (get("APP_GOOGLE") or "on").strip().lower() == "off"


def operator_host_only() -> bool:
    """APP_OPERATOR_ACCESS=host: the operator passphrase signs in from this
    host only. From the public side it is neither offered nor accepted."""
    return (get("APP_OPERATOR_ACCESS") or "public").strip().lower() == "host"


def signin_settings_problem() -> Optional[str]:
    """A misspelt value must not read as the open setting."""
    # "pin" was the old name for "not Google-only". It still means that, and
    # no longer means a PIN: main.py logs when a unit still carries it.
    if (get("APP_SIGNIN") or "").strip().lower() not in ("", "google", "pin"):
        return "APP_SIGNIN must be google or unset"
    if (get("APP_GOOGLE") or "on").strip().lower() not in ("on", "off"):
        return "APP_GOOGLE must be on or off"
    if (get("APP_OPERATOR_ACCESS") or "public").strip().lower() not in ("public", "host"):
        return "APP_OPERATOR_ACCESS must be public or host"
    if google_off() and google_only_in_public():
        return "APP_GOOGLE=off with APP_SIGNIN=google leaves the public side no way to sign in"
    return None


def oauth_mock() -> bool:
    """Testco (and boxed tests) use a local fake instead of accounts.google.com."""
    return (get("APP_GOOGLE_OAUTH_MOCK") or "").strip().lower() in ("1", "true", "yes")


def oauth_client_path() -> Optional[Path]:
    """Path to the OAuth client JSON. Path only — never log contents."""
    raw = get("YAMIN_OAUTH_CLIENT") or get("GOOGLE_OAUTH_CLIENT")
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_file() else None


def google_token_key_list() -> Optional[List[str]]:
    """Fernet keys from APP_GOOGLE_TOKEN_KEY (comma-separated new,old).

    Returns the list, or None if unset. Never logs the values. Connect routes
    call config.require when they need the key; signing in never does.
    """
    raw = get("APP_GOOGLE_TOKEN_KEY")
    if not raw:
        return None
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    return keys or None
