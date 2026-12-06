import redis
import os
import time
import logging
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Redis setup
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
r = redis.from_url(REDIS_URL, decode_responses=True)

PACING_KEY = "meta_api_pacing_delay"

def get_pacing_delay():
    """Vráti aktuálne nastavenú pauzu v sekundách (zdieľanú cez Redis)."""
    try:
        delay = r.get(PACING_KEY)
        return float(delay) if delay else 0.0
    except Exception as e:
        logger.error(f"Error reading pacing from Redis: {e}")
        return 0.0

def set_pacing_delay(usage_percentage):
    """
    Nastaví pauzu na základe vyťaženia API.
    - < 70%: 0.0s (Plná rýchlosť)
    - 70-85%: 2.0s (Mierne spomalenie)
    - 85-95%: 5.0s (Silné spomalenie)
    - > 95%: 15.0s (Kritické spomalenie)
    """
    try:
        new_delay = 0.0
        if usage_percentage > 95:
            new_delay = 15.0
        elif usage_percentage > 85:
            new_delay = 5.0
        elif usage_percentage > 70:
            new_delay = 2.0
        
        # Zapíšeme do Redisu s expiráciou 5 minút (ak by worker padol, systém sa vráti do normálu)
        r.set(PACING_KEY, str(new_delay), ex=300)
    except Exception as e:
        logger.error(f"Error setting pacing in Redis: {e}")

def wait_if_needed():
    """Vykoná pauzu, ak je v Redise nastavené spomalenie."""
    delay = get_pacing_delay()
    if delay > 0:
        logger.info(f"Rate Limiter: Adaptive pacing active. Waiting {delay}s...")
        time.sleep(delay)
