"""
i18n.py — Internationalization helper for 404Watcher
Supports: English (en), Czech (cs), Slovak (sk)
"""

import json
import os
import httpx
from functools import lru_cache
from pathlib import Path

SUPPORTED_LANGS = ("en", "cs", "sk")
DEFAULT_LANG = "en"
COUNTRY_TO_LANG = {
    "CZ": "cs",
    "SK": "sk",
}

TRANSLATIONS_DIR = Path(__file__).parent / "translations"

# In-memory cache for translations
_translations: dict = {}

# In-memory cache for IP → country (simple dict, max 10K entries)
_ip_cache: dict = {}
_IP_CACHE_MAX = 10000


# Values shown in legal pages and contact links; set them in .env
_PLACEHOLDERS = {
    "SUPPORT_EMAIL": os.getenv("SUPPORT_EMAIL") or "support@example.com",
    "SERVICE_OPERATOR": os.getenv("SERVICE_OPERATOR") or "[operator name and company ID, set SERVICE_OPERATOR in .env]",
}


def load_translations() -> dict:
    """Load all translation JSON files at startup. Returns dict keyed by lang code."""
    global _translations
    for lang in SUPPORTED_LANGS:
        filepath = TRANSLATIONS_DIR / f"{lang}.json"
        if filepath.exists():
            with open(filepath, "r", encoding="utf-8-sig") as f:
                raw = f.read()
            # Operator details come from .env, never from the repository
            for token, value in _PLACEHOLDERS.items():
                raw = raw.replace("{{" + token + "}}", json.dumps(value)[1:-1])
            _translations[lang] = json.loads(raw)
            print(f"[i18n] Loaded translations for '{lang}' ({filepath.name})")
        else:
            print(f"[i18n] WARNING: Translation file missing: {filepath}")
    return _translations

# Auto-load on import
load_translations()


def get_translations(lang: str) -> dict:
    """Get translation dict for a given language. Falls back to EN if not found."""
    if lang in _translations:
        return _translations[lang]
    return _translations.get(DEFAULT_LANG, {})


def get_country_from_ip(ip: str) -> str | None:
    """
    Get country code from IP address using Country.is API.
    Returns ISO 3166-1 alpha-2 country code (e.g., 'CZ', 'SK') or None.
    Results are cached in-memory.
    """
    # Skip private/local IPs
    if not ip or ip in ("127.0.0.1", "::1", "localhost") or ip.startswith(("10.", "192.168.", "172.")):
        return None

    # Check cache
    if ip in _ip_cache:
        return _ip_cache[ip]

    try:
        response = httpx.get(f"https://api.country.is/{ip}", timeout=2.0)
        if response.status_code == 200:
            data = response.json()
            country = data.get("country")
            # Cache the result
            if len(_ip_cache) < _IP_CACHE_MAX:
                _ip_cache[ip] = country
            return country
    except Exception as e:
        print(f"[i18n] IP geolocation failed for {ip}: {e}")

    return None


def detect_language_from_ip(ip: str) -> str:
    """Detect language based on IP address country. Returns lang code."""
    country = get_country_from_ip(ip)
    if country and country in COUNTRY_TO_LANG:
        return COUNTRY_TO_LANG[country]
    return DEFAULT_LANG


def detect_language(request) -> str:
    """
    Detect language for a request. Priority:
    1. URL prefix (/cs/, /sk/) — handled by route, not here
    2. Cookie 'preferred_lang'
    3. IP geolocation
    4. Default: 'en'
    """
    # Check cookie
    cookie_lang = request.cookies.get("preferred_lang")
    if cookie_lang and cookie_lang in SUPPORTED_LANGS:
        return cookie_lang

    # Check IP
    client_ip = _get_client_ip(request)
    if client_ip:
        lang = detect_language_from_ip(client_ip)
        if lang != DEFAULT_LANG:
            return lang

    return DEFAULT_LANG


def _get_client_ip(request) -> str | None:
    """Extract client IP from request, respecting proxy headers."""
    # Check X-Forwarded-For (behind reverse proxy like Nginx/Traefik)
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        # First IP in the chain is the real client IP
        return forwarded.split(",")[0].strip()

    # Check X-Real-IP
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip.strip()

    # Fall back to direct connection
    if request.client:
        return request.client.host

    return None


def get_localized_url(request, path: str) -> str:
    """
    Get a localized version of a path for RedirectResponse.
    Uses detect_language to find the right prefix.
    """
    # Ensure path starts with /
    clean_path = path if path.startswith("/") else f"/{path}"
    
    # Ignorujeme funkčné cesty, ktoré nemajú lokalizované verzie (vylúčime prefixy z main.py middleware)
    excluded_prefixes = ("/static", "/api", "/auth", "/ads", "/robots.txt")
    if clean_path.startswith(excluded_prefixes):
        return clean_path

    lang = detect_language(request)
    if lang == DEFAULT_LANG:
        return clean_path
    
    # Avoid double prefixing
    for l in SUPPORTED_LANGS:
        if clean_path.startswith(f"/{l}/") or clean_path == f"/{l}":
            return clean_path

    return f"/{lang}{clean_path}"


def get_lang_url(current_path: str, target_lang: str) -> str:
    """
    Generate URL for switching to a different language.
    Strips existing lang prefix and adds the new one.
    """
    # Remove existing language prefix if present
    clean_path = current_path
    for lang in SUPPORTED_LANGS:
        prefix = f"/{lang}/"
        if clean_path.startswith(prefix):
            clean_path = "/" + clean_path[len(prefix):]
            break
        elif clean_path == f"/{lang}":
            clean_path = "/"
            break

    # Add new language prefix (EN is the default, no prefix)
    if target_lang == DEFAULT_LANG:
        return clean_path
    else:
        prefix = f"/{target_lang}"
        if clean_path == "/":
            return prefix
        else:
            return f"{prefix}{clean_path}"
