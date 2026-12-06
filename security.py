import os
from cryptography.fernet import Fernet
from dotenv import load_dotenv

load_dotenv()

# Získame kľúč z .env, ak neexistuje, mal by byť vygenerovaný manuálne raz pri startu
# Ale pre zjednodušenie budeme fallbackovať na default (treba upozorniť v .env.example)
ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY")

if not ENCRYPTION_KEY:
    # Stored Meta access tokens are encrypted with this key. A temporary key would make
    # them unreadable after a restart, so refuse to start instead.
    raise RuntimeError("ENCRYPTION_KEY is not set. Generate one with: "
                       "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"")

cipher_suite = Fernet(ENCRYPTION_KEY.encode())

def encrypt_token(token: str) -> str:
    if not token:
        return None
    return cipher_suite.encrypt(token.encode()).decode()

def decrypt_token(encrypted_token: str) -> str:
    if not encrypted_token:
        return None
    try:
        return cipher_suite.decrypt(encrypted_token.encode()).decode()
    except Exception:
        return encrypted_token

import hmac
import hashlib

def generate_appsecret_proof(access_token: str, app_secret: str) -> str:
    """
    Generates the appsecret_proof (HMAC-SHA256) required by Meta Graph API.
    """
    if not access_token or not app_secret:
        return None
    return hmac.new(
        app_secret.encode('utf-8'),
        msg=access_token.encode('utf-8'),
        digestmod=hashlib.sha256
    ).hexdigest()
