import os
from sqlalchemy import func
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
import models

# --- User Operations ---
def get_user_by_facebook_id(db: Session, fb_id: str):
    return db.query(models.User).filter(models.User.facebook_id == fb_id).first()

def get_user(db: Session, user_id: int):
    return db.query(models.User).filter(models.User.id == user_id).first()

def get_all_users(db: Session):
    return db.query(models.User).all()

def update_email_preference(db: Session, user_id: int, preference: str):
    user = get_user(db, user_id)
    if user:
        user.email_notification_preference = preference
        db.commit()
        db.refresh(user)
    return user

# --- Ad Account Operations ---
# Nová štruktúra tierov (jún 2026): len 3 platené tiery, všetky s hodinovými auto skenmi.
TIER_LIMITS = {
    "FREE": 0,
    "SOLO": 10,
    "PRO": 50,
    "AGENCY_MAX": int(os.getenv("MAX_AD_ACCOUNTS", "200"))
}

MANUAL_CHECK_LIMITS = {
    "FREE": 0,
    "SOLO": 10,
    "PRO": 50,
    "AGENCY_MAX": int(os.getenv("MAX_AD_ACCOUNTS", "200"))
}

def check_for_daily_reset(db: Session, user: models.User, commit: bool = True):
    """
    Checks if we entered a new day in EU timezone (CET/CEST).
    If yes, resets the manual_checks_today counter.
    Returns True if reset happened, False otherwise.
    """
    if not user.last_manual_check_date:
        return False

    # EU Time Calculation (Fixed UTC+1 for simplicity, matches user request)
    now_utc = datetime.utcnow()
    now_eu = now_utc + timedelta(hours=1)
    
    last_check_utc = user.last_manual_check_date
    last_check_eu = last_check_utc + timedelta(hours=1)
    
    # Compare DATES in EU time
    if last_check_eu.date() < now_eu.date():
        user.manual_checks_today = 0
        user.last_manual_check_date = now_utc # Update to 'now' to mark the reset
        if commit:
            db.commit()
            db.refresh(user)
        return True
    
    return False

def increment_manual_check(db: Session, user: models.User) -> bool:
    """
    Checks if user can perform a manual check today.
    If yes, increments the counter and returns True.
    If no (limit reached), returns False.
    """
    # Fix for "detached instance" error: Re-fetch user in this session
    db_user = db.query(models.User).filter(models.User.id == user.id).first()
    if not db_user:
        return False 
        
    # 0. Check subscription status
    user_status = str(db_user.subscription_status or "INACTIVE").strip().upper()
    has_active_subscription = (user_status in ["ACTIVE", "ON_TRIAL"])
    is_valid_period = (db_user.subscription_end_date and db_user.subscription_end_date > datetime.utcnow())
    
    if not has_active_subscription and not is_valid_period and db_user.tier != "FREE":
        return False

    # 1. Proactive Reset (Timezone Corrected)
    check_for_daily_reset(db, db_user, commit=False)
    
    # Normalize Tier
    tier = str(db_user.tier or "FREE").strip().upper()
    limit = MANUAL_CHECK_LIMITS.get(tier, 0)
    
    # 2. Check limit
    if db_user.manual_checks_today >= limit:
        return False
        
    # 3. Increment
    db_user.manual_checks_today += 1
    db_user.last_manual_check_date = datetime.utcnow()
    
    db.commit()
    db.refresh(db_user)
    
    # Update the passed user object too
    user.manual_checks_today = db_user.manual_checks_today
    user.last_manual_check_date = db_user.last_manual_check_date
    
    return True

def get_user_active_accounts_count(db: Session, user_id: int):
    return db.query(models.AdAccount)\
        .filter(models.AdAccount.user_id == user_id)\
        .filter(models.AdAccount.is_active == True)\
        .count()

def trim_active_accounts_to_limit(db: Session, user_id: int, limit: int) -> int:
    """
    Deaktivuje (is_active=False) monitorovane ucty nad ramec `limit`. Pouzite pri
    downgrade tieru a pri expiracii (limit=0 -> deaktivuje vsetky). Ponecha prvych
    `limit` uctov (podla id). Vracia pocet deaktivovanych. Idempotentne.
    """
    active = db.query(models.AdAccount)\
        .filter(models.AdAccount.user_id == user_id)\
        .filter(models.AdAccount.is_active == True)\
        .order_by(models.AdAccount.id.asc())\
        .all()
    if len(active) <= limit:
        return 0
    to_deactivate = active[limit:]
    for acct in to_deactivate:
        acct.is_active = False
    db.commit()
    return len(to_deactivate)

def get_user_ad_accounts(db: Session, user_id: int):
    return db.query(models.AdAccount)\
        .filter(models.AdAccount.user_id == user_id)\
        .order_by(func.lower(models.AdAccount.name).asc())\
        .all()

def get_ad_account(db: Session, account_sql_id: int):
    return db.query(models.AdAccount).filter(models.AdAccount.id == account_sql_id).first()

def create_or_update_ad_account(db: Session, user_id: int, account_data: dict):
    """
    Uloží alebo aktualizuje reklamný účet.
    account_data očakáva: {'account_id': 'act_123', 'name': 'Moja Kampan'}
    """
    existing = db.query(models.AdAccount).filter(
        models.AdAccount.account_id == account_data["account_id"],
        models.AdAccount.user_id == user_id
    ).first()
    
    if existing:
        existing.name = account_data["name"]
        db.commit()
        db.refresh(existing)
        return existing
    
    # Pre nové účty kontrolujeme limit ak sú defaultne zapnuté
    # ALE tu ich vytvárame ako is_active=True (staršie rozhodnutie), tak to potiahneme cez toggle_account_active radšej
    # alebo tu pridáme kontrolu.
    
    new_account = models.AdAccount(
        user_id=user_id,
        account_id=account_data["account_id"],
        name=account_data["name"],
        is_active=False # Zmeníme na False by default pri vytvorení aby sme predišli bypassu limitov
    )
    db.add(new_account)
    db.commit()
    db.refresh(new_account)
    return new_account

def toggle_account_active(db: Session, account_sql_id: int, active: bool):
    acct = get_ad_account(db, account_sql_id)
    if acct:
        if active:
            # Kontrola limitu a predplatného
            user = get_user(db, acct.user_id)
            if not user:
                raise ValueError("User not found.")
            
            # Robust normalization for tier and status
            user_tier = str(user.tier or "FREE").strip().upper()
            user_status = str(user.subscription_status or "INACTIVE").strip().upper()
            
            # Allow access if ACTIVE, ON_TRIAL, or if CANCELED but period hasn't ended
            has_active_subscription = (user_status in ["ACTIVE", "ON_TRIAL"])
            is_valid_period = (user.subscription_end_date and user.subscription_end_date > datetime.utcnow())
            
            # FREE tier users can toggle 1 account regardless of "active" subscription status
            if user_tier != "FREE":
                if not has_active_subscription and not is_valid_period:
                     # Only block if NOT active and NOT in valid period
                     raise ValueError("Monitoring is not enabled for this user. Sign in again to refresh access.")

            current_active = get_user_active_accounts_count(db, acct.user_id)
            limit = TIER_LIMITS.get(user_tier, 0)
            
            if current_active >= limit:
                raise ValueError(f"Limit of {limit} monitored accounts reached. The operator can raise MAX_AD_ACCOUNTS.")
        
        acct.is_active = active
        db.commit()
        db.refresh(acct)
    return acct

def mass_toggle_accounts(db: Session, user_id: int, account_ids: list[int], active: bool):
    """
    Hromadne zapne/vypne monitoring pre zoznam účtov.
    Vykona kontrolu limitov pred aktivaciou.
    """
    user = get_user(db, user_id)
    if not user:
        raise ValueError("User not found.")

    # 1. Ak zapíname, musíme skontrolovať limity
    if active:
        user_tier = str(user.tier or "FREE").strip().upper()
        user_status = str(user.subscription_status or "INACTIVE").strip().upper()
        
        if user_tier != "FREE":
            has_active_subscription = (user_status in ["ACTIVE", "ON_TRIAL"])
            is_valid_period = (user.subscription_end_date and user.subscription_end_date > datetime.utcnow())
            
            if not has_active_subscription and not is_valid_period:
                 raise ValueError("Monitoring is not enabled for this user. Sign in again to refresh access.")
             
        limit = TIER_LIMITS.get(user_tier, 0)
        
        # Kolko je aktivnych teraz (mimo tych, ktore chceme zapnut - pre istotu pocitame vsetky)
        # Efektivnejsie: Zratajme len tie, ktore su aktivne a NIE su v nasom zozname (tie ostanu aktivne)
        # + priratame velkost nasho zoznamu.
        
        current_others_active = db.query(models.AdAccount)\
            .filter(models.AdAccount.user_id == user_id)\
            .filter(models.AdAccount.is_active == True)\
            .filter(models.AdAccount.id.notin_(account_ids))\
            .count()
            
        future_total = current_others_active + len(account_ids)
        
        if future_total > limit:
             raise ValueError(f"Action would exceed the limit of {limit} monitored accounts (target: {future_total}). The operator can raise MAX_AD_ACCOUNTS.")

    # 2. Bulk Update
    # Filtrujeme, aby sme updatli len tie patriace userovi
    db.query(models.AdAccount)\
        .filter(models.AdAccount.user_id == user_id)\
        .filter(models.AdAccount.id.in_(account_ids))\
        .update({models.AdAccount.is_active: active}, synchronize_session=False)
        
    db.commit()
    return True

# --- Reports & Issues ---
def create_initial_report(db: Session, account_sql_id: int, check_type: str = "SINGLE", batch_id: str = None):
    """Vytvorí prázdny report so statusom PENDING."""
    new_report = models.CheckReport(
        account_id=account_sql_id,
        check_type=check_type,
        batch_id=batch_id,
        status="PENDING",
        summary_text="Waiting in queue...",
        created_at=datetime.utcnow()
    )
    db.add(new_report)
    db.commit()
    db.refresh(new_report)
    
    # Auto-cleanup: Monitor only the last 20 reports per account
    try:
        cleanup_old_reports(db, account_sql_id, retention=20)
    except Exception as e:
        print(f"Cleanup failed for account {account_sql_id}: {e}")
        
    return new_report

def cleanup_old_reports(db: Session, account_id: int, retention: int = 20):
    """
    Keeps only the latest `retention` reports for a given account.
    Deletes older ones to keep DB clean.
    """
    # 1. Identify IDs to KEEP (Top N newest)
    keep_ids_subquery = db.query(models.CheckReport.id)\
                 .filter(models.CheckReport.account_id == account_id)\
                 .order_by(models.CheckReport.created_at.desc())\
                 .limit(retention)\
                 .subquery() # This is a SELECT statement

    # 2. Identify IDs to DELETE (All for this account NOT in keep list)
    # We fetch them as list to use with IN operator safely for both tables
    reports_to_delete = db.query(models.CheckReport.id)\
        .filter(models.CheckReport.account_id == account_id)\
        .filter(models.CheckReport.id.notin_(keep_ids_subquery))\
        .all()
    
    delete_ids = [r.id for r in reports_to_delete]

    if delete_ids:
        try:
            # A. Delete Issues first (Child)
            db.query(models.CheckIssue)\
              .filter(models.CheckIssue.report_id.in_(delete_ids))\
              .delete(synchronize_session=False)

            # B. Delete Reports (Parent)
            db.query(models.CheckReport)\
              .filter(models.CheckReport.id.in_(delete_ids))\
              .delete(synchronize_session=False)
            
            db.commit()
        except Exception as e:
            print(f"Cleanup error for account {account_id}: {e}")
            db.rollback()

def update_report_status(db: Session, report_id: int, status: str, summary: str = None, finished: bool = False):
    report = db.query(models.CheckReport).filter(models.CheckReport.id == report_id).first()
    if report:
        report.status = status
        if summary:
            report.summary_text = summary
        if status == "RUNNING" and not report.started_at:
            report.started_at = datetime.utcnow()
        if finished:
            report.finished_at = datetime.utcnow()
        db.commit()
        db.refresh(report)
    return report

def save_issues_to_report(db: Session, report_id: int, issues: list):
    for issue in issues:
        new_issue = models.CheckIssue(
            report_id=report_id,
            campaign_name=issue.get("campaign_name", "Unknown"),
            ad_id=issue.get("ad_id", "Unknown"),
            url=issue.get("url", ""),
            error_code=str(issue.get("error", "UNKNOWN")),
            clicks=issue.get("clicks", 0)
        )
        db.add(new_issue)
    db.commit()

def get_account_reports(db: Session, account_sql_id: int, limit: int = 20):
    return db.query(models.CheckReport)\
        .filter(models.CheckReport.account_id == account_sql_id)\
        .order_by(models.CheckReport.created_at.desc())\
        .limit(limit)\
        .all()

def get_report_by_id(db: Session, report_id: int):
    return db.query(models.CheckReport).filter(models.CheckReport.id == report_id).first()

def get_report_issues(db: Session, report_id: int):
    return db.query(models.CheckIssue).filter(models.CheckIssue.report_id == report_id).all()

def get_latest_global_stats(db: Session, user_id: int):
    """
    Vráti globálny status pre dashboard:
    - Kedy bežala posledná kontrola (iba BULK)
    - Zoznam všetkých issues z POSLEDNÝCH reportov pre každý aktívny účet.
    - Status 'is_running' ak sa práve niečo kontroluje.
    """
    accounts = get_user_ad_accounts(db, user_id)
    # We check all accounts for running reports, but only active ones for issues list
    active_accounts = [a for a in accounts if a.is_active]
    
    BULK_TYPES = ["SCHEDULED", "MANUAL_BULK", "FREE_AUDIT"]
    
    # 1. Najprv nájdeme NAJNOVŠÍ batch_id pre daného usera
    # Hľadáme naprieč všetkými jeho účtami najnovší report typu BULK
    latest_bulk_report = db.query(models.CheckReport)\
        .join(models.AdAccount)\
        .filter(models.AdAccount.user_id == user_id, models.CheckReport.check_type.in_(BULK_TYPES))\
        .order_by(models.CheckReport.created_at.desc())\
        .first()
        
    if not latest_bulk_report:
        return {
            "last_check_time": None,
            "issues": [],
            "accounts_count": 0,
            "is_running": False,
            "active_count": 0
        }

    target_batch_id = latest_bulk_report.batch_id
    last_check_time = latest_bulk_report.created_at
    
    # 2. Zistíme, či tento batch (alebo iný aktuálny) ešte beží
    is_running = False
    active_count = 0
    running_reports = db.query(models.CheckReport)\
        .join(models.AdAccount)\
        .filter(models.AdAccount.user_id == user_id, models.CheckReport.status.in_(["PENDING", "RUNNING"]))\
        .all()
    
    if running_reports:
        is_running = True
        active_count = len(running_reports)

    # 3. Ak máme batch_id, vytiahneme VŠETKY reporty z tohto konkrétneho batchu
    all_issues = []
    checked_batch_count = 0
    
    if target_batch_id:
        batch_reports = db.query(models.CheckReport)\
            .filter(models.CheckReport.batch_id == target_batch_id)\
            .all()
            
        checked_batch_count = len(batch_reports)
        for report in batch_reports:
            if report.status == "ISSUES_FOUND":
                issues = get_report_issues(db, report.id)
                for issue in issues:
                    all_issues.append({
                        "id": issue.id,
                        "account_name": report.account.name,
                        "campaign_name": issue.campaign_name,
                        "ad_id": issue.ad_id,
                        "url": issue.url,
                        "error_code": issue.error_code,
                        "clicks": issue.clicks
                    })
    else:
        # Fallback pre staré reporty bez batch_id (použijeme pôvodnú 20min logiku)
        threshold = last_check_time - timedelta(minutes=20)
        batch_reports = db.query(models.CheckReport)\
            .join(models.AdAccount)\
            .filter(models.AdAccount.user_id == user_id, 
                    models.CheckReport.check_type.in_(BULK_TYPES),
                    models.CheckReport.created_at >= threshold)\
            .all()
        
        checked_batch_count = len(batch_reports)
        for report in batch_reports:
            if report.status == "ISSUES_FOUND":
                issues = get_report_issues(db, report.id)
                for issue in issues:
                    all_issues.append({
                        "id": issue.id,
                        "account_name": report.account.name,
                        "campaign_name": issue.campaign_name,
                        "ad_id": issue.ad_id,
                        "url": issue.url,
                        "error_code": issue.error_code,
                        "clicks": issue.clicks
                    })

    return {
        "last_check_time": last_check_time.isoformat() if last_check_time else None,
        "issues": all_issues,
        "accounts_count": checked_batch_count,
        "is_running": is_running,
        "active_count": active_count
    }

# --- Notification Email Operations ---
def get_user_notification_emails(db: Session, user_id: int):
    return db.query(models.NotificationEmail).filter(models.NotificationEmail.user_id == user_id).all()

def add_notification_email(db: Session, user_id: int, email: str):
    email_obj = models.NotificationEmail(user_id=user_id, email=email)
    db.add(email_obj)
    db.commit()
    db.refresh(email_obj)
    return email_obj

def delete_notification_email(db: Session, email_id: int):
    db.query(models.NotificationEmail).filter(models.NotificationEmail.id == email_id).delete()
    db.commit()

def get_latest_checks_summary(db: Session, user_id: int):
    """
    Vráti finálny report pre každý účet, ktorý user má.
    Použijeme to pre "Global Dashboard Status".
    """
    accounts = get_user_ad_accounts(db, user_id)
    summary = {
        "total_accounts": len(accounts),
        "issues_count": 0,
        "last_check_time": None,
        "status": "OK", # Alebo ISSUES_FOUND
        "issues_list": []
    }
    
    for acc in accounts:
        # Get latest finished report
        last_rep = db.query(models.CheckReport)\
            .filter(models.CheckReport.account_id == acc.id)\
            .filter(models.CheckReport.finished_at != None)\
            .order_by(models.CheckReport.finished_at.desc())\
            .first()
            
        if last_rep:
            # Update global timestamp (max time)
            if summary["last_check_time"] is None or last_rep.finished_at > summary["last_check_time"]:
                summary["last_check_time"] = last_rep.finished_at
            
            # If report has issues
            if last_rep.status == "ISSUES_FOUND":
                rep_issues = get_report_issues(db, last_rep.id)
                summary["issues_count"] += len(rep_issues)
                summary["status"] = "ISSUES_FOUND"
                for issue in rep_issues:
                    summary["issues_list"].append({
                        "account_name": acc.name,
                        "campaign": issue.campaign_name,
                        "ad_id": issue.ad_id,
                        "url": issue.url,
                        "error": issue.error_code,
                        "clicks": issue.clicks
                    })

    return summary

# --- Admin Operations ---
def reset_user_data(db: Session, user_id: int):
    """
    Deletes all AdAccounts and CheckReports for a user.
    Used for resetting test accounts.
    """
    # 1. Reports (via AdAccounts cascading or direct)
    # Since reports are linked to accounts, we often need to delete them first if cascade isn't set up perfectly,
    # or rely on relationship cascade. Safety first: delete reports explicitly.
    
    # Get all account IDs
    account_ids = [a.id for a in get_user_ad_accounts(db, user_id)]
    
    if account_ids:
        # Delete Reports and related Issues
        # 1. Fetch Report IDs to delete Issues first
        report_ids = db.query(models.CheckReport.id).filter(models.CheckReport.account_id.in_(account_ids)).all()
        report_ids = [r.id for r in report_ids]
        
        if report_ids:
            db.query(models.CheckIssue).filter(models.CheckIssue.report_id.in_(report_ids)).delete(synchronize_session=False)

        # 2. Delete Reports
        db.query(models.CheckReport).filter(models.CheckReport.account_id.in_(account_ids)).delete(synchronize_session=False)
        
        # 3. Delete Accounts
        db.query(models.AdAccount).filter(models.AdAccount.id.in_(account_ids)).delete(synchronize_session=False)

    db.commit()
    return True
