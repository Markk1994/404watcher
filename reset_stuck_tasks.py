from sqlalchemy.orm import Session
import models
import database
import logging
from datetime import datetime

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def clear_stuck_tasks():
    db = database.SessionLocal()
    try:
        # Debug connection
        import os
        db_url = os.getenv("DATABASE_URL", "NOT_SET")
        print(f"DEBUG: Connecting to DB... URL starts with: {db_url[:10]}...")
        
        # Find all reports that are stuck in PENDING or RUNNING
        stuck_reports = db.query(models.CheckReport).filter(
            models.CheckReport.status.in_(["PENDING", "RUNNING"])
        ).all()
        
        if not stuck_reports:
            print("No stuck tasks found in database (PENDING/RUNNING).")
        else:
            print(f"Found {len(stuck_reports)} stuck reports. Resetting...")
            
            for report in stuck_reports:
                acct_name = report.account.name if report.account else "Unknown Account"
                print(f" - Resetting Report #{report.id} ({acct_name}) -> ERROR")
                
                report.status = "ERROR"
                report.summary = "Manual Reset: System cleaned up."
                report.finished_at = datetime.utcnow()
        
        db.commit()
        print("Database cleanup committed.")
        
    except Exception as e:
        print(f"Error executing cleanup: {e}")
        db.rollback()
    finally:
        db.close()

def clear_redis_queue():
    try:
        import redis
        import os
        r = redis.from_url(os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0"))
        r.flushall()
        logger.info("Redis FLUSHALL executed. All Celery queues cleared.")
    except Exception as e:
        logger.error(f"Redis flush failed (might be expected if running locally without redis/docker): {e}")

if __name__ == "__main__":
    clear_stuck_tasks()
    clear_redis_queue()
