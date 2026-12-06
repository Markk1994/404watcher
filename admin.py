
import os
import requests
import logging
from fastapi import APIRouter, Depends, HTTPException, Request, Response, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from typing import Optional
import models, database, auth, crud, i18n
from datetime import datetime

# Router Setup
router = APIRouter(prefix="/admin", tags=["admin"])
templates = Jinja2Templates(directory="templates")
# Public tracking / app IDs (empty = disabled), see .env.example
for _key, _env in {"ga4_id": "GA4_ID", "google_ads_id": "GOOGLE_ADS_ID",
                   "meta_pixel_id": "META_PIXEL_ID", "facebook_app_id": "FACEBOOK_APP_ID"}.items():
    templates.env.globals[_key] = os.getenv(_env, "")
templates.env.globals["support_email"] = os.getenv("SUPPORT_EMAIL") or "support@example.com"
templates.env.globals["base_url"] = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")

# Admin user IDs, comma-separated (e.g. ADMIN_USER_IDS=1). Empty = no admin access.
ADMIN_IDS = [int(x) for x in os.getenv("ADMIN_USER_IDS", "").split(",") if x.strip().isdigit()]
logger = logging.getLogger(__name__)

# --- Dependencies ---
def get_current_admin(user: models.User = Depends(auth.get_current_user_from_cookie)):
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    
    if user.id not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return user

# --- Routes ---

@router.get("/", response_class=HTMLResponse)
def admin_dashboard(
    request: Request,
    db: Session = Depends(database.get_db),
    user: Optional[models.User] = Depends(auth.get_current_user_from_cookie)
):
    if not user:
        return RedirectResponse(i18n.get_localized_url(request, "/login?next=/admin"), status_code=302)
    
    if user.id not in ADMIN_IDS:
        return HTMLResponse("<h1>403 Forbidden</h1><p>Admin privileges required.</p>", status_code=403)

    # Prepare enhanced user data
    users_data = []
    all_users = db.query(models.User).order_by(models.User.id.asc()).all()
    
    from sqlalchemy import func, desc

    for u in all_users:
        try:
            # DEBUG: Print exact connection info
            logger.info(f"DB Engine: {db.get_bind().url}")
            
            # 1. Accounts Stats (Direct DB Query for robustness)
            # FORCE refresh of session
            db.expire_all()
            
            synced_count = db.query(models.AdAccount).filter(models.AdAccount.user_id == u.id).count()
            monitored_count = db.query(models.AdAccount).filter(models.AdAccount.user_id == u.id, models.AdAccount.is_active == True).count()
            
            # DEBUG: Fetch actual IDs
            all_account_ids = db.query(models.AdAccount.account_id).filter(models.AdAccount.user_id == u.id).all()
            logger.info(f"User {u.id} accounts: {all_account_ids}")
            
            # 2. Total Issues Found (Aggregation)
            # CheckIssue -> CheckReport -> AdAccount -> User
            total_issues = db.query(func.count(models.CheckIssue.id))\
                .join(models.CheckReport, models.CheckIssue.report_id == models.CheckReport.id)\
                .join(models.AdAccount, models.CheckReport.account_id == models.AdAccount.id)\
                .filter(models.AdAccount.user_id == u.id)\
                .scalar() or 0
            
            # 3. Last Bulk Check
            # STRICTLY find report with batch_id (needed for aggregation). Ignore legacy orphans.
            last_bulk = db.query(models.CheckReport)\
                .join(models.AdAccount)\
                .filter(models.AdAccount.user_id == u.id)\
                .filter(models.CheckReport.batch_id.isnot(None))\
                .order_by(desc(models.CheckReport.created_at))\
                .first()
                
            last_bulk_date = last_bulk.created_at if last_bulk else None
            last_bulk_id = last_bulk.id if last_bulk else None
            
            # 4. Tier Duration (Approximation: Days since registration)
            days_active = (datetime.utcnow() - u.created_at).days if u.created_at else 0
            
            users_data.append({
                "user": u,
                "synced_count": synced_count,
                "monitored_count": monitored_count,
                "total_issues": total_issues,
                "last_bulk_date": last_bulk_date,
                "last_bulk_id": last_bulk_id,
                "days_active": days_active
            })
        except Exception as e:
            logger.error(f"Error processing user {u.id}: {e}")
            users_data.append({
                "user": u,
                "synced_count": 0,
                "monitored_count": 0,
                "total_issues": 0,
                "last_bulk_date": None,
                "last_bulk_id": None,
                "days_active": 0,
                "error": str(e)
            })

    
    # Calculate Global Totals
    global_synced_count = sum(item["synced_count"] for item in users_data)
    global_monitored_count = sum(item["monitored_count"] for item in users_data)
    global_issues_count = sum(item["total_issues"] for item in users_data)
    
    # Calculate Tier Counts (nová 3-tierová štruktúra)
    tier_counts = {
        "UNSUBSCRIBED": 0,
        "SOLO": 0,
        "PRO": 0,
        "AGENCY_MAX": 0
    }

    for item in users_data:
        t = str(item["user"].tier or "FREE").upper().strip()
        # Handle legacy / unsubscribed
        if t == "FREE":
            tier_counts["UNSUBSCRIBED"] += 1
        elif t in ("STARTER", "FREELANCER"):
            tier_counts["SOLO"] += 1
        elif t == "AGENCY":
            tier_counts["AGENCY_MAX"] += 1
        elif t in tier_counts:
            tier_counts[t] += 1
        else:
            tier_counts["UNSUBSCRIBED"] += 1

    return templates.TemplateResponse(request=request, name="admin_dashboard.html", context={
        "request": request,
        "t": i18n.get_translations(request),
        "users_data": users_data,
        "admin": user,
        "global_synced_count": global_synced_count,
        "global_monitored_count": global_monitored_count,
        "global_issues_count": global_issues_count,
        "tier_counts": tier_counts
    })



@router.get("/users/{user_id}/last-bulk-report")
def get_last_bulk_report(
    user_id: int,
    db: Session = Depends(database.get_db),
    admin: models.User = Depends(get_current_admin)
):
    """
    Returns a consolidated summary of the LAST Bulk Check (Manual or Auto).
    Aggregates all issues from all reports with the same batch_id.
    """
    from sqlalchemy import desc
    
    # 1. Find the most recent BULK report to identify the batch_id
    # STRICTLY require batch_id
    last_bulk_report = db.query(models.CheckReport)\
        .join(models.AdAccount)\
        .filter(models.AdAccount.user_id == user_id)\
        .filter(models.CheckReport.batch_id.isnot(None))\
        .order_by(desc(models.CheckReport.created_at))\
        .first()
        
    if not last_bulk_report or not last_bulk_report.batch_id:
        return {"found": False, "message": "No bulk check found."}
        
    batch_id = last_bulk_report.batch_id
    created_at = last_bulk_report.created_at
    
    # 2. Fetch ALL reports for this batch
    batch_reports = db.query(models.CheckReport)\
        .filter(models.CheckReport.batch_id == batch_id)\
        .all()
        
    # 3. Aggregate Stats & Issues
    total_accounts = len(batch_reports)
    total_issues = 0
    issues_list = []
    
    for rep in batch_reports:
        rep_issues = db.query(models.CheckIssue).filter(models.CheckIssue.report_id == rep.id).all()
        total_issues += len(rep_issues)
        
        # Get Account Name
        acc_name = rep.account.name if rep.account else "Unknown Account"
        
        for issue in rep_issues:
            issues_list.append({
                "account": acc_name,
                "campaign": issue.campaign_name,
                "ad_id": issue.ad_id,
                "url": issue.url,
                "error": issue.error_code
            })
            
    return {
        "found": True,
        "date": created_at.isoformat(),
        "batch_id": batch_id,
        "total_accounts": total_accounts,
        "total_issues": total_issues,
        "issues": issues_list
    }

@router.post("/users/{user_id}/reset")
def reset_user_test_data(
    user_id: int,
    db: Session = Depends(database.get_db),
    admin: models.User = Depends(get_current_admin)
):
    """
    Hard reset for a specific user. Wipes Ad Accounts and CheckReports.
    Useful for recording fresh demos.
    """
    try:
        crud.reset_user_data(db, user_id)
        return {"status": "success", "message": f"User {user_id} data wiped. Ready for fresh recording."}
    except Exception as e:
        logger.error(f"Failed to reset user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

