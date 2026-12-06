from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
import os
from dotenv import load_dotenv

load_dotenv()

import models, database, auth, api_ads, crud, services, admin, i18n
from apscheduler.schedulers.background import BackgroundScheduler
from contextlib import asynccontextmanager

# Načítanie prekladov pri štarte
i18n.load_translations()

# Vytvorí tabuľky v databáze (ak neexistujú)
models.Base.metadata.create_all(bind=database.engine)

# Scheduler Setup
scheduler = BackgroundScheduler()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    # Automatické skeny každú hodinu pre všetky platené tiery
    scheduler.add_job(services.run_global_scheduled_check, 'cron', hour='*', minute=0, timezone='Europe/Prague')
    scheduler.add_job(services.check_expiring_tokens, 'cron', hour=10, minute=0, timezone='Europe/Prague')
    # Aplikacia odlozenych downgradov tesne pred obnovou (deferred downgrade)

    scheduler.start()
    print("Scheduler started (Jobs: Ad Check hourly, Sub Sync 06:00, Token Check 10:00 Europe/Prague).")
    yield
    # Shutdown
    scheduler.shutdown()

app = FastAPI(title="Facebook Ads Link Checker SaaS", lifespan=lifespan)

# Trust proxy headers (for HTTPS behind a reverse proxy)
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

app.add_middleware(
    ProxyHeadersMiddleware,
    trusted_hosts=["*"] # Trust all proxies since we are behind Traefik/Nginx
)
app.add_middleware(
    TrustedHostMiddleware, 
    allowed_hosts=["*"]
)

app.include_router(auth.router)
app.include_router(api_ads.router)
app.include_router(admin.router)

# Setup Templates
templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

# Override TemplateResponse to automatically inject i18n context
original_template_response = templates.TemplateResponse
def custom_template_response(request: Request, name: str, context: dict, *args, **kwargs):
    if hasattr(request.state, "lang"):
        context["lang"] = request.state.lang
        context["t"] = request.state.t
        context["current_path"] = request.url.path
    else:
        context["lang"] = "en"
        context["t"] = i18n.get_translations("en")
        context["current_path"] = request.url.path
    return original_template_response(request, name, context, *args, **kwargs)

templates.TemplateResponse = custom_template_response
templates.env.globals['get_lang_url'] = i18n.get_lang_url
# Public tracking / app IDs (empty = disabled), see .env.example
for _key, _env in {"ga4_id": "GA4_ID", "google_ads_id": "GOOGLE_ADS_ID",
                   "meta_pixel_id": "META_PIXEL_ID", "facebook_app_id": "FACEBOOK_APP_ID"}.items():
    templates.env.globals[_key] = os.getenv(_env, "")
templates.env.globals["support_email"] = os.getenv("SUPPORT_EMAIL") or "support@example.com"
templates.env.globals["base_url"] = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
templates.env.globals["manual_limits"] = crud.MANUAL_CHECK_LIMITS

# Language Middleware
@app.middleware("http")
async def language_middleware(request: Request, call_next):
    path = request.url.path
    
    # Ignorujeme statické súbory, API a funkčné cesty
    if path.startswith(("/static", "/api", "/auth", "/ads", "/admin", "/robots.txt")) or "." in path:
        return await call_next(request)

    lang = "en"
    if path.startswith("/cs/") or path == "/cs":
        lang = "cs"
    elif path.startswith("/sk/") or path == "/sk":
        lang = "sk"
    else:
        # Sme na EN verzii (bez prefixu). Skontrolujeme, či netreba presmerovať.
        cookie_lang = request.cookies.get("preferred_lang")
        if not cookie_lang:
            # Prvá návšteva - detegujeme IP a presmerujeme ak treba
            detected = i18n.detect_language(request)
            if detected != "en":
                target = f"/{detected}{path}" if path != "/" else f"/{detected}"
                return RedirectResponse(target)
        elif cookie_lang in ["cs", "sk"]:
            # Máme v cookie CS/SK, ale sme na EN verzii -> presmerujeme na prefix
            target = f"/{cookie_lang}{path}" if path != "/" else f"/{cookie_lang}"
            return RedirectResponse(target)

    request.state.lang = lang
    request.state.t = i18n.get_translations(lang)
    
    response = await call_next(request)
    response.set_cookie(key="preferred_lang", value=lang, max_age=60*60*24*365)
    return response

# API endpoint for language switcher to set cookie
@app.get("/api/set-language/{lang}")
async def set_language(lang: str, request: Request):
    target = request.query_params.get("redirect", "/")
    response = RedirectResponse(target)
    if lang in i18n.SUPPORTED_LANGS:
        response.set_cookie(key="preferred_lang", value=lang, max_age=60*60*24*365)
    return response

# Custom decorator pre multi-jazykové cesty
def marketing_route(path: str, response_class=HTMLResponse):
    def decorator(func):
        # 1. Registrácia základnej cesty (EN)
        app.get(path, response_class=response_class)(func)
        
        # 2. Registrácia lokalizovaných ciest
        for lang in ["cs", "sk"]:
            prefix = f"/{lang}"
            
            # Skúsime nájsť lokalizovaný slug pre blogy
            slug_found = False
            if path.startswith("/blog/"):
                original_slug = path.replace("/blog/", "")
                try:
                    translations = i18n.get_translations(lang)
                    localized_slug = translations.get("blog_slugs", {}).get(original_slug)
                    if localized_slug:
                        localized_path = f"{prefix}/blog/{localized_slug}"
                        app.get(localized_path, response_class=response_class)(func)
                        slug_found = True
                except:
                    pass
            
            # Ak to nie je blog alebo sme nenašli lokalizovaný slug, použijeme štandardný prefix
            if not slug_found:
                new_path = f"{prefix}{path if path != '/' else ''}"
                app.get(new_path, response_class=response_class)(func)
        return func
    return decorator

def marketing_post_route(path: str, response_class=HTMLResponse):
    def decorator(func):
        app.post(path, response_class=response_class)(func)
        for lang in ["cs", "sk"]:
            prefix = f"/{lang}"
            new_path = f"{prefix}{path if path != '/' else ''}"
            app.post(new_path, response_class=response_class)(func)
        return func
    return decorator

@app.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    # A self-hosted monitoring app is private: keep it out of search engines.
    return PlainTextResponse("User-agent: *" + chr(10) + "Disallow: /" + chr(10))

@app.exception_handler(404)
async def custom_404_handler(request: Request, exc):
    return templates.TemplateResponse(request=request, name="404.html", context={"request": request}, status_code=404)



@marketing_route("/")
def read_root(request: Request, user: models.User = Depends(auth.get_current_user_from_cookie)):
    if user:
        lang = getattr(request.state, 'lang', 'en')
        prefix = f"/{lang}" if lang != 'en' else ""
        return RedirectResponse(i18n.get_localized_url(request, "/dashboard"))
    return RedirectResponse(i18n.get_localized_url(request, "/login"))

@marketing_route("/login")
def login_page(request: Request):
    fb_app_id = os.getenv("FACEBOOK_APP_ID")
    return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "fb_app_id": fb_app_id})

@marketing_route("/logout")
def logout(request: Request, response: Response):
    response = RedirectResponse(i18n.get_localized_url(request, "/login"))
    response.delete_cookie("access_token", path="/")
    return response

@marketing_route("/privacy")
def privacy_policy(request: Request):
    return templates.TemplateResponse(request=request, name="privacy.html", context={"request": request})

@marketing_route("/terms")
def terms_of_service(request: Request):
    return templates.TemplateResponse(request=request, name="terms.html", context={"request": request})

@marketing_route("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(database.get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        return RedirectResponse(i18n.get_localized_url(request, "/login"))
    
    # Re-fetch user in THIS session to avoid cross-session errors
    user = crud.get_user(db, user.id)
    if not user:
        return RedirectResponse(i18n.get_localized_url(request, "/login"))
    
    # Načítame účty
    crud.check_for_daily_reset(db, user)  # Force check reset on dashboard load (EU time)
    accounts = crud.get_user_ad_accounts(db, user.id)
    
    # Global Stats
    stats = crud.get_latest_global_stats(db, user.id)
    
    user_tier = str(user.tier or "FREE").strip().upper()
    active_count = crud.get_user_active_accounts_count(db, user.id)
    limit = crud.TIER_LIMITS.get(user_tier, 1 if user_tier == "FREE" else 0)
    
    manual_check_limit = crud.MANUAL_CHECK_LIMITS.get(user_tier, 0)
    
    # Calculate access rights
    from datetime import datetime
    is_active = (user.subscription_status == 'ACTIVE')
    is_valid_period = (user.subscription_end_date and user.subscription_end_date > datetime.utcnow())
    has_valid_subscription = (user_tier != 'FREE') and (is_active or is_valid_period)
    
    print(f"DEBUG: user={user.id}, tier={user_tier}, active_count={active_count}, limit={limit}", flush=True)
    
    return templates.TemplateResponse(request=request, name="dashboard.html", context={
        "request": request, 
        "t": i18n.get_translations(request),
        "user": user,
        "accounts": accounts,
        "stats": stats,
        "active_count": active_count,
        "tier_limit": limit,
        "manual_check_limit": manual_check_limit,
        "has_valid_subscription": has_valid_subscription
    })

@marketing_route("/report/{report_id}", response_class=HTMLResponse)
def view_report(report_id: int, request: Request, db: Session = Depends(database.get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        return RedirectResponse(i18n.get_localized_url(request, "/login"))
    
    report = crud.get_report_by_id(db, report_id)
    if not report:
         raise HTTPException(status_code=404, detail="Report not found")
         
    # Check if report belongs to user's account (security check)
    if report.account.user_id != user.id:
         raise HTTPException(status_code=403, detail="Not authorized")

    issues = crud.get_report_issues(db, report_id)
    
    return templates.TemplateResponse(request=request, name="report.html", context={
        "request": request,
        "user": user,
        "report": report,
        "issues": issues
    })

@app.post("/api/user/email-preference")
def update_email_preference(
    data: dict, 
    db: Session = Depends(database.get_db), 
    user: models.User = Depends(auth.get_current_user_from_cookie)
):
    if not user:
        raise HTTPException(status_code=401)
    
    pref = data.get("preference")
    if pref not in ["ALL", "ONLY_ERRORS"]:
        raise HTTPException(status_code=400, detail="Invalid preference")
        
    crud.update_email_preference(db, user.id, pref)
    return {"status": "ok", "preference": pref}
