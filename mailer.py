import smtplib
import os
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formataddr
from typing import List
import logging

logger = logging.getLogger(__name__)

# SMTP Configuration (should be in .env)
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_FROM = os.getenv("SMTP_FROM") or SMTP_USER
SENDER_NAME = os.getenv("SENDER_NAME", "404Watcher")

BASE_URL = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
DASHBOARD_URL = f"{BASE_URL}/dashboard"

# ──────────────────────────────────────────────────────────────────────────────
def _email_head():
    """Common <head> styles for all emails - Light Studio theme matching the new landing page."""
    return """
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <style>
        body { font-family: 'Inter', 'Segoe UI', Arial, sans-serif; background-color: #f8fafc; margin: 0; padding: 20px; color: #334155; }
        .email-container { max-width: 700px; margin: 0 auto; background-color: #ffffff; border-radius: 20px; overflow: hidden; border: 1px solid #e2e8f0; box-shadow: 0 10px 30px rgba(15, 23, 42, 0.05); }
        .email-header { background: #ffffff; padding: 32px; text-align: center; border-bottom: 1px solid #f1f5f9; }
        .logo-box { display: inline-block; width: 42px; height: 42px; background: #2563eb; border-radius: 12px; line-height: 42px; font-size: 14px; font-weight: 900; color: white; text-align: center; vertical-align: middle; }
        .logo-text { display: inline-block; font-size: 22px; font-weight: 900; color: #0f172a; letter-spacing: -0.03em; vertical-align: middle; margin-left: 12px; }
        .email-body { padding: 32px; }
        .email-footer { padding: 24px 32px; text-align: center; color: #94a3b8; font-size: 12px; background-color: #f8fafc; border-top: 1px solid #f1f5f9; }
        .email-footer a { color: #2563eb; text-decoration: none; font-weight: 600; }
        .section-title { color: #0f172a; font-size: 11px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.1em; margin-bottom: 12px; margin-top: 0; }
        .status-banner { padding: 24px 32px; text-align: center; color: white; }
        .status-banner span { font-size: 24px; font-weight: 900; letter-spacing: -0.02em; }
    </style>
    """


def _email_header_html():
    """Branded header with 4W logo matching the web."""
    return """
    <div class="email-header">
        <span class="logo-box">4W</span>
        <span class="logo-text">404Watcher</span>
    </div>
    """


def _email_footer_html():
    """Standard footer."""
    return f"""
    <div class="email-footer">
        This is an automated report from <a href="{DASHBOARD_URL}">404Watcher</a>.<br>
        &copy; 2026 404Watcher App. All rights reserved.
    </div>
    """


def _build_account_table_rows(accounts_data: list = None, account_names: list = None):
    """Build numbered table rows for account listing.
    Returns (rows_html, count).
    """
    if accounts_data:
        count = len(accounts_data)
        sorted_data = sorted(accounts_data, key=lambda x: x.get("name", "").lower())
        rows = ""
        for i, acc in enumerate(sorted_data, 1):
            name = acc.get("name", "Unknown")
            acc_id = acc.get("account_id", "N/A")
            bg = "#ffffff" if i % 2 != 0 else "#f8fafc"
            rows += (
                f'<tr style="background-color: {bg};">'
                f'<td style="padding: 10px 12px; border-bottom: 1px solid #f1f5f9; color: #94a3b8; font-size: 12px; text-align: center; width: 40px;">{i}</td>'
                f'<td style="padding: 10px 12px; border-bottom: 1px solid #f1f5f9; color: #1e293b; font-size: 13px; font-weight: 600;">{name}</td>'
                f'<td style="padding: 10px 12px; border-bottom: 1px solid #f1f5f9; color: #64748b; font-size: 12px; font-family: monospace;">{acc_id}</td>'
                f'</tr>'
            )
        return rows, count
    elif account_names:
        count = len(account_names)
        sorted_names = sorted(account_names, key=str.lower)
        rows = ""
        for i, name in enumerate(sorted_names, 1):
            bg = "#ffffff" if i % 2 != 0 else "#f8fafc"
            rows += (
                f'<tr style="background-color: {bg};">'
                f'<td style="padding: 10px 12px; border-bottom: 1px solid #f1f5f9; color: #94a3b8; font-size: 12px; text-align: center; width: 40px;">{i}</td>'
                f'<td style="padding: 10px 12px; border-bottom: 1px solid #f1f5f9; color: #1e293b; font-size: 13px; font-weight: 600;">{name}</td>'
                f'<td style="padding: 10px 12px; border-bottom: 1px solid #f1f5f9; color: #64748b; font-size: 12px;">&mdash;</td>'
                f'</tr>'
            )
        return rows, count
    return "", 0


def _account_table_html(rows: str, title: str = "Scanned Accounts"):
    """Renders a full account table section."""
    return f"""
    <div style="margin: 24px 0;">
        <p class="section-title">{title}</p>
        <div style="border: 1px solid #f1f5f9; border-radius: 12px; overflow: hidden;">
            <table style="width: 100%; border-collapse: collapse;">
                <thead>
                    <tr style="background-color: #f8fafc;">
                        <th style="padding: 12px; text-align: center; color: #64748b; font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; border-bottom: 1px solid #f1f5f9; width: 40px;">#</th>
                        <th style="padding: 12px; text-align: left; color: #64748b; font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; border-bottom: 1px solid #f1f5f9;">Account Name</th>
                        <th style="padding: 12px; text-align: left; color: #64748b; font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; border-bottom: 1px solid #f1f5f9;">Account ID</th>
                    </tr>
                </thead>
                <tbody>
                    {rows}
                </tbody>
            </table>
        </div>
    </div>
    """


def _cta_button(text: str, url: str, color_from: str = "#2563eb", color_to: str = "#4f46e5"):
    """Gradient CTA button matching web UI."""
    return f"""
    <div style="text-align: center; margin: 32px 0 8px 0;">
        <a href="{url}" style="display: inline-block; padding: 16px 36px; background: linear-gradient(135deg, {color_from}, {color_to}); color: white; text-decoration: none; border-radius: 12px; font-weight: 800; font-size: 15px; letter-spacing: -0.01em; box-shadow: 0 4px 15px rgba(37, 99, 235, 0.2);">{text}</a>
    </div>
    """


def _send_email(recipients: List[str], subject: str, html: str):
    """Common email sending logic."""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((SENDER_NAME, SMTP_FROM))
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(html, "html"))

    try:
        if not SMTP_USER or not SMTP_PASS:
            logger.warning("SMTP credentials not set. Skipping email.")
            return

        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.sendmail(SMTP_FROM, recipients, msg.as_string())

        logger.info(f"Email sent: '{subject}' to {len(recipients)} recipients.")
    except Exception as e:
        logger.error(f"Failed to send email '{subject}': {e}")


# ──────────────────────────────────────────────────────────────────────────────
# 1. ISSUE NOTIFICATION — Broken links found
# ──────────────────────────────────────────────────────────────────────────────

def send_issue_notification(recipients: List[str], issues: List[dict], accounts_data: list = None):
    """
    Sends a 'Broken Links Found' email.
    issues: list of dicts with account_name, campaign_name, ad_id, url, error keys.
    accounts_data: optional list of dicts with name + account_id for full account listing.
    """
    if not recipients:
        logger.warning("No recipients configured for email notification.")
        return

    logger.info(f"Sending issue notification to {len(recipients)} recipients...")

    # Build issue rows
    issue_rows = ""
    for issue in issues:
        issue_rows += (
            '<tr>'
            f'<td style="padding: 12px; border-bottom: 1px solid #f1f5f9; color: #1e293b; font-size: 11px; font-weight: 600;">{issue.get("account_name", "Unknown")}</td>'
            f'<td style="padding: 12px; border-bottom: 1px solid #f1f5f9; color: #475569; font-size: 11px; line-height: 1.4;">{issue.get("campaign_name", "Unknown")}</td>'
            f'<td style="padding: 12px; border-bottom: 1px solid #f1f5f9; color: #64748b; font-size: 11px; font-family: monospace;">{issue.get("ad_id", "Unknown")}</td>'
            f'<td style="padding: 12px; border-bottom: 1px solid #f1f5f9;"><a href="{issue.get("url", "#")}" style="color: #e11d48; text-decoration: underline; font-size: 11px; word-break: break-all;">{issue.get("url", "Unknown")}</a></td>'
            '</tr>'
        )

    issue_count = len(issues)

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        {_email_head()}
    </head>
    <body>
        <div class="email-container">
            {_email_header_html()}
            
            <div class="status-banner" style="background: linear-gradient(135deg, #f43f5e, #e11d48);">
                <span>⚠️ Broken Links Found</span>
            </div>
            
            <div class="email-body">
                <p style="color: #475569; font-size: 16px; margin-top: 0; line-height: 1.6;">
                    During the latest scan, we found <strong style="color: #e11d48;">{issue_count} broken link{'s' if issue_count != 1 else ''}</strong> in your Facebook Ad Accounts. Action is required to prevent wasting your budget.
                </p>
                
                <!-- Issues Table -->
                <div style="margin: 24px 0;">
                    <p class="section-title">Critical Issues</p>
                    <div style="border: 1px solid #fecaca; border-radius: 12px; overflow: hidden;">
                        <table style="width: 100%; border-collapse: collapse;">
                            <thead>
                                <tr style="background-color: #fff1f2;">
                                    <th style="padding: 12px; text-align: left; color: #be123c; font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; border-bottom: 1px solid #fecaca; width: 18%;">Account</th>
                                    <th style="padding: 12px; text-align: left; color: #be123c; font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; border-bottom: 1px solid #fecaca; width: 25%;">Campaign</th>
                                    <th style="padding: 12px; text-align: left; color: #be123c; font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; border-bottom: 1px solid #fecaca; width: 12%;">Ad ID</th>
                                    <th style="padding: 12px; text-align: left; color: #be123c; font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; border-bottom: 1px solid #fecaca; width: 45%;">INVALID URL</th>
                                </tr>
                            </thead>
                            <tbody>
                                {issue_rows}
                            </tbody>
                        </table>
                    </div>
                </div>
                

                <div style="margin-top: 32px; padding: 20px; background-color: #fff1f2; border-radius: 12px; text-align: center; border: 1px solid #fecaca;">
                    <p style="color: #be123c; font-size: 14px; margin: 0; line-height: 1.5; font-weight: 600;">
                        Action Required: Please review these ads immediately in your Facebook Ads Manager to disable them or correct the invalid destination URLs.
                    </p>
                </div>

                {_cta_button("Open Ads Manager", "https://adsmanager.facebook.com/", "#f43f5e", "#e11d48")}
            </div>
            {_email_footer_html()}
        </div>
    </body>
    </html>
    """

    _send_email(recipients, f"⚠️ {issue_count} Broken Link{'s' if issue_count != 1 else ''} Found in Your Facebook Ads", html)


# ──────────────────────────────────────────────────────────────────────────────
# 2. SUCCESS NOTIFICATION — No broken links
# ──────────────────────────────────────────────────────────────────────────────

def send_success_notification(recipients: List[str], account_names=None, accounts_data: list = None):
    """
    Sends a 'No Issues Found' email.
    accounts_data: list of dicts with 'name' and 'account_id' keys (preferred)
    account_names: legacy fallback - list of plain account name strings
    """
    if not recipients:
        return

    logger.info(f"Sending SUCCESS notification to {len(recipients)} recipients...")

    # Get account count for the summary text
    _, count = _build_account_table_rows(accounts_data=accounts_data, account_names=account_names)

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        {_email_head()}
    </head>
    <body>
        <div class="email-container">
            {_email_header_html()}
            
            <div class="status-banner" style="background: linear-gradient(135deg, #10b981, #059669);">
                <span>All Clear! ✅</span>
            </div>
            
            <div class="email-body">
                <h2 style="color: #0f172a; margin-top: 0; font-size: 20px; font-weight: 800;">Great news! No broken links found.</h2>
                <p style="color: #64748b; font-size: 15px; line-height: 1.6;">
                    We just finished scanning <strong style="color: #10b981;">{count} Facebook Ad Accounts</strong> and every landing page is working perfectly. Your budget is safe.
                </p>
                

                {_cta_button("Open Dashboard", DASHBOARD_URL, "#10b981", "#059669")}
            </div>
            {_email_footer_html()}
        </div>
    </body>
    </html>
    """

    _send_email(recipients, f"✅ All Clear: {count} accounts scanned, no broken links", html)


# ──────────────────────────────────────────────────────────────────────────────
# 3. TOKEN EXPIRATION WARNING — Token expires in X days
# ──────────────────────────────────────────────────────────────────────────────

def send_token_expiration_warning(recipients: List[str], user_name: str, days_remaining: int):
    """
    Sends a warning email that the user's Facebook Ads connection will expire soon.
    """
    if not recipients:
        return

    logger.info(f"Sending token expiration WARNING to {len(recipients)} recipients ({days_remaining} days left)...")

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        {_email_head()}
    </head>
    <body>
        <div class="email-container">
            {_email_header_html()}
            
            <div class="status-banner" style="background: linear-gradient(135deg, #f59e0b, #d97706);">
                <span>⏳ Connection Expiring</span>
            </div>
            
            <div class="email-body">
                <h2 style="color: #0f172a; margin-top: 0; font-size: 20px; font-weight: 800;">Hi {user_name},</h2>
                <p style="color: #475569; font-size: 16px; line-height: 1.6;">
                    Your Facebook Ads connection will expire in <strong style="color: #d97706;">{days_remaining} day{'s' if days_remaining != 1 else ''}</strong>.
                </p>
                <p style="color: #64748b; font-size: 14px; line-height: 1.6;">
                    Once expired, we won't be able to scan your ads. To keep monitoring active, simply log in to your dashboard to renew the connection automatically.
                </p>
                
                <div style="margin: 24px 0; padding: 16px; background: #fffbeb; border: 1px solid #fef3c7; border-radius: 12px;">
                    <p style="color: #d97706; font-size: 13px; font-weight: 700; margin: 0;">
                        It only takes 5 seconds — just click below to renew.
                    </p>
                </div>
                
                {_cta_button("Renew Connection", DASHBOARD_URL, "#f59e0b", "#d97706")}
            </div>
            {_email_footer_html()}
        </div>
    </body>
    </html>
    """

    _send_email(recipients, f"⏳ Your Facebook Ads connection expires in {days_remaining} day{'s' if days_remaining != 1 else ''}", html)


# ──────────────────────────────────────────────────────────────────────────────
# 4. TOKEN EXPIRED — Monitoring stopped
# ──────────────────────────────────────────────────────────────────────────────

def send_token_expired_notification(recipients: List[str], user_name: str):
    """
    Sends a notification that the user's Facebook Ads token has expired and monitoring has stopped.
    """
    if not recipients:
        return

    logger.info(f"Sending token EXPIRED notification to {len(recipients)} recipients...")

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        {_email_head()}
    </head>
    <body>
        <div class="email-container">
            {_email_header_html()}
            
            <div class="status-banner" style="background: linear-gradient(135deg, #dc2626, #991b1b);">
                <span>🔴 Monitoring Stopped</span>
            </div>
            
            <div class="email-body">
                <h2 style="color: #0f172a; margin-top: 0; font-size: 20px; font-weight: 800;">Hi {user_name},</h2>
                <p style="color: #475569; font-size: 16px; line-height: 1.6;">
                    Your Facebook Ads connection has <strong style="color: #dc2626;">expired</strong>. We are no longer monitoring your ad accounts.
                </p>
                
                <div style="margin: 24px 0; padding: 16px; background: #fef2f2; border: 1px solid #fee2e2; border-radius: 12px;">
                    <p style="color: #dc2626; font-size: 13px; font-weight: 700; margin: 0;">
                        ⚠️ Your budget is currently unprotected. Reconnect now to resume scans.
                    </p>
                </div>
                
                {_cta_button("Reconnect Now", DASHBOARD_URL, "#dc2626", "#991b1b")}
            </div>
            {_email_footer_html()}
        </div>
    </body>
    </html>
    """

    _send_email(recipients, "🔴 Your Facebook Ads monitoring has stopped — action required", html)


# ──────────────────────────────────────────────────────────────────────────────
# 5. CONTACT FORM
# ──────────────────────────────────────────────────────────────────────────────
