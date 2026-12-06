from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.orm import Session
from typing import List
from pydantic import BaseModel
import database, crud, services, models, auth

router = APIRouter(prefix="/ads", tags=["ads"])

# --- DEBUG IDS REMOVED ---

def get_db():
    db = database.SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Mock user dependency (v reále by sme tu parsovali JWT token z hlavičky)
# Pre zjednodušenie teraz očakávame 'user_id' v query parametri alebo headeri
# ALEBO zatial natvrdo vratime usera ID 1 ak existuje.
def get_current_user_mock(user_id: int, db: Session = Depends(get_db)):
    user = crud.get_user(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user

class AccountResponse(BaseModel):
    id: int
    account_id: str
    name: str
    is_active: bool

    class Config:
        orm_mode = True

@router.get("/accounts", response_model=List[AccountResponse])
def list_accounts(user_id: int, force_sync: bool = False, db: Session = Depends(get_db)):
    """
    Vráti zoznam účtov. Ak `force_sync=True`, najprv ich stiahne z FB.
    """
    user = crud.get_user(db, user_id) # Zjednodušené auth
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if force_sync:
        services.sync_user_ad_accounts(db, user)
    
    return crud.get_user_ad_accounts(db, user.id)

@router.post("/accounts/{account_id}/toggle")
def toggle_monitoring(account_id: int, enable: bool, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    # Overenie vlastníctva účtu
    account = crud.get_ad_account(db, account_id)
    if not account or account.user_id != user.id:
        raise HTTPException(status_code=404, detail="Account not found")

    try:
        crud.toggle_account_active(db, account_id, enable)
        # Synchronizácia UI - vrátime počet z backendu
        active_count = crud.get_user_active_accounts_count(db, user.id)
        return {"status": "success", "is_active": enable, "active_count": active_count}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

class BulkToggleRequest(BaseModel):
    account_ids: List[int]
    enable: bool

@router.post("/accounts/bulk-toggle")
def bulk_toggle_monitoring(req: BulkToggleRequest, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    try:
        crud.mass_toggle_accounts(db, user.id, req.account_ids, req.enable)
        active_count = crud.get_user_active_accounts_count(db, user.id)
        return {"status": "success", "active_count": active_count, "message": f"Updated {len(req.account_ids)} accounts."}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/accounts/{account_id}/check")
def trigger_manual_check(account_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    """
    Spustí asynchrónnu kontrolu.
    """
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    # 1. Verify ownership
    account = crud.get_ad_account(db, account_id)
    if not account or account.user_id != user.id:
        raise HTTPException(status_code=404, detail="Account not found")

    # 2. Check & Increment Limit
    limit = crud.MANUAL_CHECK_LIMITS.get(user.tier, 0)
    if limit == 0:
        raise HTTPException(
            status_code=403, 
            detail="Manual checks are not enabled for this user. Sign in again to refresh access."
        )

    allowed = crud.increment_manual_check(db, user)
    if not allowed:
        raise HTTPException(
            status_code=403, 
            detail=f"Daily limit of {limit} manual checks reached. Your limit resets at EU midnight (00:00 CET)."
        )

    # 3. Create Report
    report = crud.create_initial_report(db, account_id)
    
    # 4. Add task
    background_tasks.add_task(services.process_check_background_task, report.id)
    
    return {
        "status": "accepted", 
        "report_id": report.id, 
        "message": "Check started in background",
        "checks_today": user.manual_checks_today
    }

class BulkCheckRequest(BaseModel):
    account_ids: List[int] = []
    check_strategy: str = "STATUS" # "INSIGHTS" or "STATUS"

@router.post("/check-all")
def trigger_bulk_check(req: BulkCheckRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    """
    Spustí hromadnú kontrolu. Ak je zoznam `account_ids` prázdny, skontroluje všetky.
    """
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
        
    # Check subscription
    user_tier = (user.tier or "FREE").strip().upper()
    user_status = (user.subscription_status or "INACTIVE").strip().upper()
    
    if user_tier != "FREE":
        from datetime import datetime
        is_active_sub = (user_status in ["ACTIVE", "ON_TRIAL"])
        is_valid_period = (user.subscription_end_date and user.subscription_end_date > datetime.utcnow())
        
        if not is_active_sub and not is_valid_period:
            raise HTTPException(status_code=403, detail="Monitoring is not enabled for this user. Sign in again to refresh access.")

    # 1. PRE-CREATE reports
    all_accounts = crud.get_user_ad_accounts(db, user.id)
    if req.account_ids:
        target_ids = set(req.account_ids)
        final_accounts = [a for a in all_accounts if a.id in target_ids]
    else:
        final_accounts = [a for a in all_accounts if a.is_active]

    if not final_accounts:
        return {"status": "ignored", "message": "No accounts to check."}

    import uuid
    batch_id = str(uuid.uuid4())
    report_ids = []
    for account in final_accounts:
        report = crud.create_initial_report(db, account.id, check_type="MANUAL_BULK", batch_id=batch_id)
        report_ids.append(report.id)

    # 2. Add task to Celery
    # Pass check_strategy from request
    services.process_bulk_check_from_reports.delay(user.id, report_ids, check_strategy=req.check_strategy)
    
    return {"status": "accepted", "message": f"Bulk check initialized for {len(report_ids)} accounts. Strategy: {req.check_strategy}"}

@router.get("/accounts/{account_id}/reports")
def list_account_reports(account_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    """Vráti históriu reportov pre daný účet."""
    if not user:
         raise HTTPException(status_code=401, detail="Not authenticated")
         
    # Check ownership
    account = crud.get_ad_account(db, account_id)
    if not account or account.user_id != user.id:
        raise HTTPException(status_code=404, detail="Account not found or access denied")
        
    return crud.get_account_reports(db, account_id)

@router.get("/reports/{report_id}")
def get_report_detail(report_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
         raise HTTPException(status_code=401, detail="Not authenticated")
    
    report = db.query(models.CheckReport).filter(models.CheckReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
        
    # Check ownership via account
    if not report.account or report.account.user_id != user.id:
         raise HTTPException(status_code=403, detail="Access denied")
         
    return report

@router.get("/reports/{report_id}/issues")
def get_report_issues(report_id: int, db: Session = Depends(get_db)):
    issues = db.query(models.CheckIssue).filter(models.CheckIssue.report_id == report_id).all()
    return issues

@router.get("/stats")
def get_global_stats(db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return crud.get_latest_global_stats(db, user.id)

# --- Notification Email API ---

class EmailRequest(BaseModel):
    email: str

@router.get("/settings/emails")
def get_notification_emails(db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return crud.get_user_notification_emails(db, user.id)

@router.post("/settings/emails")
def add_notification_email(req: EmailRequest, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return crud.add_notification_email(db, user.id, req.email)

@router.delete("/settings/emails/{email_id}")
def delete_notification_email(email_id: int, db: Session = Depends(get_db), user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    crud.delete_notification_email(db, email_id)
    return {"status": "success"}
