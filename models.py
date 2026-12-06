from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.orm import relationship
from datetime import datetime
from database import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=True) # Z Facebooku nemusíme vždy dostať email
    facebook_id = Column(String, unique=True, index=True) # ID užívateľa na FB
    full_name = Column(String)
    
    # Tokeny
    access_token = Column(String) # Long-lived token
    token_expires_at = Column(DateTime)
    
    # Access (self-hosted edition: set on every login in auth.facebook_login)
    tier = Column(String, default="FREE")  # internal limit key, see crud.TIER_LIMITS
    subscription_status = Column(String, default="INACTIVE")  # ACTIVE = may monitor
    subscription_end_date = Column(DateTime, nullable=True)

    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Manual check tracking (daily quota)
    manual_checks_today = Column(Integer, default=0)
    last_manual_check_date = Column(DateTime, nullable=True)

    # Email Preferences
    # "ALL" = Every check, "ONLY_ERRORS" = Only when issues found
    email_notification_preference = Column(String, default="ONLY_ERRORS")

    ad_accounts = relationship("AdAccount", back_populates="owner", cascade="all, delete-orphan")
    notification_emails = relationship("NotificationEmail", back_populates="user", cascade="all, delete-orphan")

class AdAccount(Base):
    __tablename__ = "ad_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    
    account_id = Column(String, index=True) # act_12345678
    name = Column(String)
    is_active = Column(Boolean, default=False) # Užívateľ si vyberie, ktoré chce kontrolovať
    
    owner = relationship("User", back_populates="ad_accounts")
    reports = relationship("CheckReport", back_populates="account", cascade="all, delete-orphan")

class CheckReport(Base):
    __tablename__ = "check_reports"

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("ad_accounts.id"))
    
    check_type = Column(String, default="SINGLE") # "SINGLE" alebo "BULK"
    batch_id = Column(String, nullable=True, index=True) # ID celej dávky (pre hromadné kontroly)
    status = Column(String) # "PENDING", "RUNNING", "COMPLETED", "ISSUES_FOUND", "ERROR"
    summary_text = Column(String) # Krátky textový súhrn
    created_at = Column(DateTime, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    
    account = relationship("AdAccount", back_populates="reports")
    issues = relationship("CheckIssue", back_populates="report", cascade="all, delete-orphan")

class CheckIssue(Base):
    __tablename__ = "check_issues"
    
    id = Column(Integer, primary_key=True, index=True)
    report_id = Column(Integer, ForeignKey("check_reports.id"))
    
    campaign_name = Column(String)
    ad_id = Column(String)
    url = Column(String)
    error_code = Column(String) # 404, 500, SSL_ERROR...
    clicks = Column(Integer, default=0) # Added for read_insights demo
    
    report = relationship("CheckReport", back_populates="issues")

class NotificationEmail(Base):
    __tablename__ = "notification_emails"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    email = Column(String, index=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    
    user = relationship("User", back_populates="notification_emails")
