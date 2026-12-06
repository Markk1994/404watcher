import logging
import requests
from requests.exceptions import RequestException
import time
from sqlalchemy.orm import Session
import threading
import database, ad_checker, crud, models, mailer
from security import decrypt_token
from celery_app import app
from datetime import datetime, timedelta
import uuid

logger = logging.getLogger(__name__)

# Global lock to ensure sequential execution of ad checks app-wide
CHECK_LOCK = threading.Lock()

def sync_user_ad_accounts(db: Session, user: models.User):
    """
    Stiahne zoznam reklamných účtov z Facebook API a aktualizuje ich v lokálnej DB.
    """
    if not user.access_token:
        logger.warning(f"User {user.id} has no access token.")
        return []

    # --- DEMO MODE FOR APP REVIEW ---
    # --- DEMO MODE FOR APP REVIEW ---
    # (Disabled/Removed as per user request to restore Live Mode)
    # --------------------------------

    url = "https://graph.facebook.com/v24.0/me/adaccounts"
    token = decrypt_token(user.access_token)
    params = {
        "fields": "account_id,name",
        "access_token": token,
        "limit": 100
    }
    
    try:
        synced_accounts = []
        current_url = url
        current_params = params
        
        while current_url:
            r = requests.get(current_url, params=current_params)
            data = r.json()
            
            if "error" in data:
                logger.error(f"Error fetching accounts: {data['error']}")
                break
                
            accounts_data = data.get("data", [])
            for item in accounts_data:
                act_id_num = item.get("account_id")
                act_name = item.get("name", f"Account {act_id_num}")
                full_act_id = f"act_{act_id_num}"
                
                account_obj = crud.create_or_update_ad_account(
                    db, 
                    user_id=user.id, 
                    account_data={"account_id": full_act_id, "name": act_name}
                )
                synced_accounts.append(account_obj)
            
            # Pagination
            paging = data.get("paging", {})
            current_url = paging.get("next")
            current_params = {} # params already in 'next' URL
            
        return synced_accounts

    except Exception as e:
        logger.error(f"Exception fetching accounts: {e}")
        return []

def execute_check_logic(db: Session, report_id: int, check_strategy: str = "STATUS"):
    """
    Samotná logika kontroly, ktorá očakáva otvorenú DB session.
    """
    with CHECK_LOCK:
        # 1. Update status na RUNNING
        crud.update_report_status(db, report_id, status="RUNNING", summary="Checking ads...")
        
        report = db.query(models.CheckReport).filter(models.CheckReport.id == report_id).first()
        if not report:
            return [] # Return issues list

        account = report.account
        user = account.owner
        
        try:
            if not user or not user.access_token:
                crud.update_report_status(db, report_id, status="ERROR", summary="Owner token missing", finished=True)
                return []
            
            # 2. Spustenie kontroly
            token = decrypt_token(user.access_token)
            # Pass strategy to checker
            issues_found = ad_checker.check_ad_account(account.account_id, token, check_strategy=check_strategy)
            
            # 3. Uloženie Issues
            if issues_found:
                crud.save_issues_to_report(db, report_id, issues_found)
                final_status = "ISSUES_FOUND"
                summary = f"Found {len(issues_found)} issues."
            else:
                final_status = "COMPLETED" 
                summary = "No issues found."
                
            # 4. Update status na COMPLETED
            crud.update_report_status(db, report_id, status=final_status, summary=summary, finished=True)
            return issues_found # VRACIA nájdené chyby

        except Exception as e:
            logger.error(f"Task failed: {e}")
            crud.update_report_status(db, report_id, status="ERROR", summary=f"Internal Error: {str(e)}", finished=True)
            return []

@app.task(
    name="services.check_single_account",
    autoretry_for=(RequestException,),
    retry_backoff=True,
    retry_kwargs={'max_retries': 3}
)
def check_single_account(report_id: int, check_strategy: str = "STATUS"):
    """
    Samostatná úloha pre jeden účet. Zabezpečuje vlastné retries.
    """
    db = database.SessionLocal()
    try:
        # Spustíme logiku kontroly
        issues_found = execute_check_logic(db, report_id, check_strategy=check_strategy)
        
        # Po dokončení skontrolujeme, či sme boli POSLEDNÍ v rámci batchu
        report = db.query(models.CheckReport).filter(models.CheckReport.id == report_id).first()
        if report and report.batch_id:
            all_reports = db.query(models.CheckReport).filter(models.CheckReport.batch_id == report.batch_id).all()
            
            # Ak sú všetky reporty v batchi hotové (COMPLETED, ISSUES_FOUND, ERROR)
            if all(r.status in ["COMPLETED", "ISSUES_FOUND", "ERROR"] for r in all_reports):
                # ---------------- CRITICAL FIX FOR DUPLICATE EMAILS ----------------
                # Use Redis to atomically claim the right to send email
                # "setnx" returns True only if the key didn't exist
                import rate_limiter # reuse connection
                lock_key = f"email_sent_lock:{report.batch_id}"
                
                # Expiry 1 hour (dostatocny cas aby ostatne vlakna dobehli)
                if rate_limiter.r.setnx(lock_key, "1"):
                    rate_limiter.r.expire(lock_key, 3600)
                    logger.info(f"Batch {report.batch_id} finished. Lock acquired. Sending combined email.")
                    
                    # Pozbierame všetky chyby z celého batchu pre email
                    all_batch_issues = []
                    for r in all_reports:
                        issues = crud.get_report_issues(db, r.id)
                        for issue in issues:
                            all_batch_issues.append({
                                "account_name": r.account.name,
                                "ad_id": issue.ad_id,
                                "url": issue.url,
                                "error": issue.error_code,
                                "campaign_name": issue.campaign_name
                            })
                    
                    user_id = all_reports[0].account.user_id
                    user = crud.get_user(db, user_id)
                    recipients = [u.email for u in crud.get_user_notification_emails(db, user_id)]
                    
                    if recipients:
                        # Build accounts data for both email types
                        accounts_data = [{"name": r.account.name, "account_id": r.account.account_id} for r in all_reports]
                        
                        if all_batch_issues:
                            mailer.send_issue_notification(recipients, all_batch_issues, accounts_data=accounts_data)
                        elif user and user.email_notification_preference == "ALL":
                            # Send success notification (No broken links found) ONLY if preference is "ALL"
                            mailer.send_success_notification(recipients, accounts_data=accounts_data)
                        else:
                            logger.info(f"Scan for User {user_id} clean. Preference is {user.email_notification_preference if user else 'N/A'}. Skipping 'All Clear' email.")
                else:
                    logger.info(f"Batch {report.batch_id} finished, but email already sent by another worker. Skipping.")
    finally:
        db.close()

def process_check_background_task(report_id: int):
    """
    Wrapper pre samostatnú kontrolu (jeden task).
    Vytvorí si vlastnú DB session.
    """
    db = database.SessionLocal()
    try:
        execute_check_logic(db, report_id)
    finally:
        db.close()

@app.task(name="services.process_bulk_check_from_reports")
def process_bulk_check_from_reports(user_id: int, report_ids: list[int], check_strategy: str = "STATUS"):
    """
    Rozdelí reporty na samostatné úlohy s postupným odstupom (Staggering).
    Týmto sa vyhneme nárazovému prekročeniu API limitov.
    """
    # Rozostup medzi štartom jednotlivých účtov (napr. 2 sekundy, aby sme sa zmestili do limitov)
    STAGGER_SECONDS = 0.2
    
    for i, report_id in enumerate(report_ids):
        # Spustíme každú úlohu s narastajúcim odkladom (countdown)
        check_single_account.apply_async(
            args=[report_id], 
            kwargs={"check_strategy": check_strategy},
            countdown=i * STAGGER_SECONDS
        )
        
    logger.info(f"Dispatched {len(report_ids)} granular tasks for User {user_id} with {STAGGER_SECONDS}s staggering. Strategy: {check_strategy}")

@app.task(
    name="services.process_bulk_check_background_task",
    autoretry_for=(RequestException,),
    retry_backoff=True,
    retry_kwargs={'max_retries': 3}
)
def process_bulk_check_background_task(user_id: int, account_ids: list[int] = None):
    """
    Spustí kontrolu pre vybrané/všetky účty (pre plánované úlohy).
    """
    db = database.SessionLocal()
    try:
        all_accounts = crud.get_user_ad_accounts(db, user_id)
        if account_ids:
            target_ids = set(account_ids)
            final_accounts = [a for a in all_accounts if a.id in target_ids]
        else:
            final_accounts = [a for a in all_accounts if a.is_active]

        if not final_accounts:
            return

        import uuid
        batch_id = str(uuid.uuid4())
        report_ids = []
        for account in final_accounts:
            report = crud.create_initial_report(db, account.id, check_type="SCHEDULED", batch_id=batch_id)
            report_ids.append(report.id)
        
        db.close()
        process_bulk_check_from_reports(user_id, report_ids)
    except Exception as e:
        logger.error(f"Bulk check task creation failed: {e}")
    finally:
        if db: db.close()

def run_global_scheduled_check():
    """
    Volané Schedulerom každú hodinu (minute=0, Europe/Prague).
    Všetky platené tiery (SOLO, PRO, AGENCY_MAX) majú automatické skeny každú hodinu.
    FREE useri sa preskakujú (nemajú aktívne účty na monitoring).
    """
    logger.info("--- STARTING GLOBAL SCHEDULED CHECK (hourly) ---")
    PAID_TIERS = {"SOLO", "PRO", "AGENCY_MAX"}
    db = database.SessionLocal()
    try:
        users = crud.get_all_users(db)
        logger.info(f"Checking {len(users)} users.")

        for user in users:
            user_tier = str(user.tier or "FREE").strip().upper()

            if user_tier in PAID_TIERS:
                logger.info(f"Scheduling bulk check for User {user.id} ({user.tier})")
                process_bulk_check_background_task.delay(user.id)
            else:
                logger.info(f"Skipping scheduled check for User {user.id} ({user.tier}) - no paid tier.")

    except Exception as e:
        logger.error(f"Global scheduled check failed: {e}")
    finally:
        db.close()
    logger.info("--- FINISHED GLOBAL SCHEDULED CHECK ---")

def run_global_check_for_all_users():
    """
    Táto funkcia bude volaná Schedulerom každých X hodín.
    """
    logger.info("--- GLOBAL SCHEDULED CHECK STARTED ---")
    db = database.SessionLocal()
    try:
        users = crud.get_all_users(db)
        logger.info(f"Found {len(users)} users to check.")
        
        for user in users:
            # Spustime bulk check pre kazdeho usera
            # Synchronne volanie 'process_bulk_check' vramci tohto vlakna?
            # Alebo vytvorime nove vlakno pre kazdeho? 
            # Kedze APScheduler bezi v BackgroundThread, mozeme to pustit sekvencne user-by-user.
            
            logger.info(f"Starting check for User ID: {user.id}")
            process_bulk_check_background_task.delay(user.id) 
            
    except Exception as e:
        logger.error(f"Global check failed: {e}")
    finally:
        db.close()
    logger.info("--- GLOBAL SCHEDULED CHECK FINISHED ---")

def check_expiring_tokens():
    """
    Checks all users for expiring or expired Meta tokens.
    Sends warning emails (7 days before) and expired emails (after expiry).
    Uses Redis to avoid sending duplicate emails.
    """
    import rate_limiter
    logger.info("--- CHECKING FOR EXPIRING TOKENS ---")
    db = database.SessionLocal()
    try:
        now = datetime.utcnow()
        warning_threshold = now + timedelta(days=7)
        users = crud.get_all_users(db)
        
        for user in users:
            if not user.token_expires_at or not user.access_token:
                continue
            
            # Resolve recipients: notification emails or user's own email
            notification_emails = crud.get_user_notification_emails(db, user.id)
            recipients = [ne.email for ne in notification_emails if ne.email]
            if not recipients and user.email:
                recipients = [user.email]
            if not recipients:
                continue
            
            user_name = user.full_name or "there"
            
            # Case 1: Token already expired
            if user.token_expires_at < now:
                lock_key = f"token_expired_sent:{user.id}"
                if rate_limiter.r.setnx(lock_key, "1"):
                    rate_limiter.r.expire(lock_key, 86400 * 30)  # 30 days TTL
                    logger.info(f"User {user.id}: Token EXPIRED. Sending notification.")
                    mailer.send_token_expired_notification(recipients, user_name)
                continue
            
            # Case 2: Token expiring within 7 days
            if user.token_expires_at <= warning_threshold:
                days_remaining = (user.token_expires_at - now).days
                if days_remaining < 1:
                    days_remaining = 1  # Show "1 day" instead of "0 days"
                
                lock_key = f"token_warning_sent:{user.id}"
                if rate_limiter.r.setnx(lock_key, "1"):
                    rate_limiter.r.expire(lock_key, 86400 * 7)  # 7 days TTL
                    logger.info(f"User {user.id}: Token expires in {days_remaining} days. Sending warning.")
                    mailer.send_token_expiration_warning(recipients, user_name, days_remaining)
                    
    except Exception as e:
        logger.error(f"Token expiration check failed: {e}")
    finally:
        db.close()
    logger.info("--- FINISHED CHECKING EXPIRING TOKENS ---")
