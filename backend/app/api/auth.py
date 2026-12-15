from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr
from datetime import datetime, timezone, timedelta
import secrets

from app.core.database import get_db
from app.core.security import (
    get_password_hash, verify_password,
    create_access_token, create_refresh_token, get_current_user
)
from app.core.config import settings
from app.models.user import User, UserRole
from app.services.event_service import EventService
from app.services.email_service import send_email
from app.core.ratelimit import limiter, account_limit, verification_mail_allowed
from app.core.turnstile import registration_open, turnstile_ok

router = APIRouter()


# ─── Schemas ──────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    confirm_password: str
    full_name: str
    organisation_name: str | None = None
    turnstile_token: str | None = None   # Cloudflare Turnstile response from the sign-up page

class OTPVerifyRequest(BaseModel):
    email: EmailStr
    otp: str

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: dict


# ─── Verification codes ───────────────────────────────────────────────────────

OTP_TTL_MINUTES = 15


def _issue_otp() -> str:
    return f"{secrets.randbelow(900000) + 100000}"


def _otp_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=OTP_TTL_MINUTES)


def existing_account_email_html(full_name: str | None) -> str:
    from html import escape
    name = escape(full_name or "there")
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;">
      <p>Hi {name},</p>
      <p>Someone just tried to create a PrepIQ account with this email address. You already have an account, so
      nothing was changed.</p>
      <p>If that was you, simply log in. If it wasn't, you can ignore this email; your account is unaffected.</p>
    </div>
    """

class RefreshRequest(BaseModel):
    refresh_token: str


# ─── Email helpers ────────────────────────────────────────────────────────────

def otp_email_html(name: str, otp: str) -> str:
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;background:#0a0e1a;color:#e2e8f0;padding:40px;border-radius:12px;">
      <div style="text-align:center;margin-bottom:32px;">
        <h1 style="color:#00d4ff;font-family:monospace;letter-spacing:4px;margin:0;">PREPIQ</h1>
        <p style="color:#6b7280;font-size:12px;margin:4px 0 0;">UK National Cyber Preparedness Learning Platform</p>
      </div>
      <h2 style="color:#ffffff;margin-bottom:8px;">Verify your account, {name.split()[0]}!</h2>
      <p style="color:#9ca3af;line-height:1.6;">Use the OTP below to complete your registration. It expires in <strong style="color:#ffffff;">10 minutes</strong>.</p>
      <div style="margin:32px 0;text-align:center;">
        <div style="display:inline-block;background:#0d1321;border:2px solid #00d4ff;border-radius:12px;padding:24px 48px;">
          <p style="color:#6b7280;font-size:12px;font-family:monospace;letter-spacing:2px;margin:0 0 8px;">VERIFICATION CODE</p>
          <p style="color:#00d4ff;font-size:42px;font-family:monospace;font-weight:bold;letter-spacing:12px;margin:0;">{otp}</p>
        </div>
      </div>
      <p style="color:#6b7280;font-size:12px;text-align:center;">If you did not create a PrepIQ account, you can safely ignore this email.</p>
    </div>
    """


# ─── Routes ───────────────────────────────────────────────────────────────────

@router.get("/registration-config")
async def registration_config():
    """Public: whether sign-up is open and the Turnstile SITE key (public by design) for the sign-up page."""
    from app.core.config import settings as _s
    return {"open": registration_open(), "turnstile_site_key": _s.TURNSTILE_SITE_KEY or None}


@router.post("/register", response_model=dict, status_code=201)
@limiter.limit("5/minute;20/hour")
async def register(
    request: Request,
    payload: RegisterRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    if not registration_open():
        raise HTTPException(status_code=503, detail="Registration is temporarily unavailable. Please try again later.")
    client_ip = request.client.host if request.client else None
    if not await turnstile_ok(payload.turnstile_token, client_ip):
        raise HTTPException(status_code=400, detail="Please complete the security check and try again.")

    # Confirm password match
    if payload.password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match")

    # Password strength
    if len(payload.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    # Hash on every path so an existing address takes as long as a new one.
    hashed = get_password_hash(payload.password)
    existing = db.query(User).filter(User.email == payload.email).first()

    if existing is None:
        otp = _issue_otp()
        user = User(
            email=payload.email,
            hashed_password=hashed,
            full_name=payload.full_name,
            verification_token=otp,
            verification_expires_at=_otp_expiry(),
            is_verified=False,
            is_active=True,
            role=UserRole.USER,
        )
        db.add(user)
        db.commit()
        if verification_mail_allowed(client_ip, payload.email):
            background_tasks.add_task(send_email, payload.email, "Your PrepIQ verification code",
                                      otp_email_html(payload.full_name, otp))
    elif not existing.is_verified:
        # Same address signing up again before verifying: issue a fresh code (rate limited above and per account).
        account_limit("resend-otp", payload.email, limit=5, window_seconds=86400)
        otp = _issue_otp()
        existing.verification_token, existing.verification_expires_at = otp, _otp_expiry()
        db.commit()
        if verification_mail_allowed(client_ip, payload.email):
            background_tasks.add_task(send_email, payload.email, "Your PrepIQ verification code",
                                      otp_email_html(existing.full_name, otp))
    else:
        # Already a verified account: tell the owner by email; the caller gets the same answer as a new sign-up.
        if verification_mail_allowed(client_ip, payload.email):
            background_tasks.add_task(send_email, payload.email, "Someone tried to register with your PrepIQ address",
                                      existing_account_email_html(existing.full_name))

    # Identical response whether or not the address already has an account.
    return {
        "message": "Registration received. Please check your email for your 6-digit verification code.",
        "email": payload.email,
    }


@router.post("/verify-otp", response_model=dict)
@limiter.limit("10/minute;30/hour")
async def verify_otp(
    request: Request,
    payload: OTPVerifyRequest,
    db: Session = Depends(get_db)
):
    # Per-account limit: a 6-digit code cannot be brute-forced by spreading guesses over many IPs.
    account_limit("verify-otp", payload.email, limit=10, window_seconds=3600)
    user = db.query(User).filter(User.email == payload.email).first()
    # One answer for unknown address, already verified, wrong code and expired code: nothing about the account leaks.
    invalid = HTTPException(status_code=400, detail="Invalid or expired code. Check your email or request a new code.")
    if not user or user.is_verified or not user.verification_token:
        raise invalid
    expires = user.verification_expires_at
    if expires is None or expires.replace(tzinfo=expires.tzinfo or timezone.utc) < datetime.now(timezone.utc):
        raise invalid
    if not secrets.compare_digest(user.verification_token, payload.otp or ""):
        raise invalid

    user.is_verified = True
    user.verification_token = None
    user.verification_expires_at = None
    db.commit()

    return {"message": "Email verified successfully. You can now log in."}


@router.post("/resend-otp", response_model=dict)
@limiter.limit("5/hour")
async def resend_otp(
    request: Request,
    email: EmailStr,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    account_limit("resend-otp", email, limit=5, window_seconds=86400)
    user = db.query(User).filter(User.email == email).first()
    if user and not user.is_verified:
        otp = _issue_otp()
        user.verification_token, user.verification_expires_at = otp, _otp_expiry()
        db.commit()
        if verification_mail_allowed(request.client.host if request.client else None, email):
            background_tasks.add_task(send_email, email, "Your new PrepIQ verification code",
                                      otp_email_html(user.full_name, otp))
    # Same answer for unknown, verified and pending addresses.
    return {"message": "If that address has an account waiting for verification, a new code has been sent."}


@router.post("/login", response_model=TokenResponse)
@limiter.limit("10/minute;30/hour")
async def login(
    request: Request,
    background_tasks: BackgroundTasks,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db)
):
    user = db.query(User).filter(User.email == form_data.username).first()
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account deactivated. Please contact support.")
    if not user.is_verified:
        raise HTTPException(
            status_code=403,
            detail="Email not verified. Please check your inbox for the 6-digit OTP."
        )

    # Update last login
    user.last_login = datetime.now(timezone.utc)
    db.commit()

    access_token = create_access_token({"sub": str(user.id)})
    refresh_token = create_refresh_token({"sub": str(user.id)})

    background_tasks.add_task(
        EventService.track_login,
        user_id=user.id,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user={
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "is_verified": user.is_verified,
        }
    )


# (The legacy GET /verify-email?token=<code> route was removed: it verified whichever pending account held a bare
#  6-digit code, with no email address and no rate limit. Verification is POST /verify-otp only.)


@router.get("/me")
async def get_me(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "role": current_user.role,
        "is_verified": current_user.is_verified,
        "organisation_id": current_user.organisation_id,
    }
