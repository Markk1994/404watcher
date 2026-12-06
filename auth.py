import os
import requests
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, status, Request, Response
from sqlalchemy.orm import Session
from pydantic import BaseModel
from dotenv import load_dotenv
import models, database, crud
from security import encrypt_token
from jose import jwt, JWTError

load_dotenv()

router = APIRouter(prefix="/auth", tags=["auth"])

FB_APP_ID = os.getenv("FACEBOOK_APP_ID")
FB_APP_SECRET = os.getenv("FACEBOOK_APP_SECRET")
JWT_SECRET = os.getenv("JWT_SECRET_KEY", "")
if len(JWT_SECRET) < 32 or JWT_SECRET.startswith("change_me"):
    # Never fall back to a known default: anyone could forge session cookies.
    raise RuntimeError("JWT_SECRET_KEY must be set to a random string of at least 32 characters "
                       "(python -c \"import secrets; print(secrets.token_urlsafe(48))\")")
ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7 # 7 days

class FacebookLoginRequest(BaseModel):
    access_token: str

class Token(BaseModel):
    access_token: str
    token_type: str

def get_db():
    db = database.SessionLocal()
    try:
        yield db
    finally:
        db.close()

def exchange_for_long_lived_token(short_token: str):
    """
    Vymení Short-Lived User Token za Long-Lived User Token (platnosť 60 dní).
    """
    url = "https://graph.facebook.com/v24.0/oauth/access_token"
    params = {
        "grant_type": "fb_exchange_token",
        "client_id": FB_APP_ID,
        "client_secret": FB_APP_SECRET,
        "fb_exchange_token": short_token
    }
    r = requests.get(url, params=params)
    data = r.json()
    
    if "error" in data:
        raise HTTPException(status_code=400, detail=f"Facebook Auth Error: {data['error'].get('message')}")
        
    return data.get("access_token"), data.get("expires_in") # seconds

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, JWT_SECRET, algorithm=ALGORITHM)
    return encoded_jwt

def get_facebook_user_info(access_token: str):
    """Získa ID a Meno užívateľa."""
    url = "https://graph.facebook.com/me"
    
    # --- PROOF INJECTION ---
    from security import generate_appsecret_proof
    proof = generate_appsecret_proof(access_token, FB_APP_SECRET)
    # -----------------------

    params = {
        "fields": "id,name,email",
        "access_token": access_token
    }
    if proof:
        params["appsecret_proof"] = proof

    r = requests.get(url, params=params)
    return r.json()

@router.post("/facebook")
def facebook_login(request: FacebookLoginRequest, response: Response, db: Session = Depends(get_db)):

    """
    Frontend pošle short-lived token, my ho vymeníme za long-lived a prihlásime usera.
    """
    if not FB_APP_ID or not FB_APP_SECRET:
         raise HTTPException(status_code=500, detail="Server misconfiguration: Missing FB App ID/Secret")

    # 1. Výmena za Long-Lived Token
    long_lived_token, expires_in_seconds = exchange_for_long_lived_token(request.access_token)
    
    # 2. Získanie info o užívateľovi (s novým tokenom)
    fb_info = get_facebook_user_info(long_lived_token)
    if "error" in fb_info:
        raise HTTPException(status_code=400, detail="Failed to fetch user info from Facebook")
        
    fb_id = fb_info.get("id")
    email = fb_info.get("email")
    name = fb_info.get("name")
    
    # 3. Uloženie do DB (Upsert)
    user = db.query(models.User).filter(models.User.facebook_id == fb_id).first()
    is_new_user = False
    
    if not user:
        is_new_user = True
        user = models.User(
            facebook_id=fb_id,
            email=email,
            full_name=name,
            access_token=encrypt_token(long_lived_token),
            token_expires_at=datetime.utcnow() + timedelta(seconds=expires_in_seconds or 5184000) # 60 dní default
        )
        db.add(user)
    else:
        # Aktualizujeme token ak už user existuje
        user.access_token = encrypt_token(long_lived_token)
        user.token_expires_at = datetime.utcnow() + timedelta(seconds=expires_in_seconds or 5184000)
        user.full_name = name # Update mena ak sa zmenilo
        if email:
            user.email = email # Update emailu ak sme ho teraz dostali (napr. Advanced Access)
    
    # Self-hosted edition: no billing, every signed-in user gets full access.
    user.tier = "AGENCY_MAX"
    user.subscription_status = "ACTIVE"

    db.commit()
    db.refresh(user)
    
    # 4. Generate our own JWT
    token_data = {"sub": str(user.id), "email": user.email}
    jwt_token = create_access_token(token_data)
    
    # 5. Set Cookie from backend (HttpOnly for security)
    # SECURITY HARDENING: Use Secure flag in Production
    is_secure = os.getenv("COOKIE_SECURE", "False").lower() == "true"
    
    response.set_cookie(
        key="access_token",
        value=jwt_token,
        httponly=True,   # CRITICAL: JS cannot access this cookie (Protects from XSS)
        max_age=604800,  # 7 days
        path="/",        # Ensure accessible on /cs, /sk, etc.
        samesite="lax",
        secure=is_secure # Dynamic based on env (True for HTTPS)
    )
    
    return {"status": "success", "message": "Logged in successfully", "is_new_user": is_new_user}


def get_current_user_from_cookie(request: Request, db: Session = Depends(get_db)):
    # We use 'access_token' cookie now for JWT
    token = request.cookies.get("access_token")
    if not token:
        return None
    
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            return None
    except JWTError:
        return None
        
    return crud.get_user(db, int(user_id))


@router.delete("/me")
def deactivate_account(
    response: Response,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user_from_cookie)
):
    """
    Vymaže účet prihláseného užívateľa a všetky jeho dáta.
    """
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    # Kaskádovité mazanie v models.py sa postará o zvyšok dát
    db.delete(user)
    db.commit()
    
    # Odhlásenie (vymazanie cookie)
    response.delete_cookie(key="access_token")
    
    return {"status": "success", "message": "Account deleted successfully"}
