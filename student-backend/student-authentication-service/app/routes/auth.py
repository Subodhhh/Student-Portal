import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import (
    create_session,
    delete_session,
    delete_student_sessions,
    get_session,
    redis_client,
)
from app.config import settings
from app.database import SessionLocal
from app.models.password_reset_token import PasswordSetupResetToken
from app.models.student import Student
from app.schemas.auth import (
    EmailChangeConfirm,
    EmailChangeRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    ResetPasswordRequest,
)
from app.services.password import hash_password, verify_password
from app.services.password_reset import LINK_TYPES, issue_reset_link

router = APIRouter(prefix="/auth", tags=["Authentication"])

LOGIN_LIMIT = 5
LOGIN_WINDOW_SECONDS = 15 * 60

FORGOT_PASSWORD_LIMIT = 3
FORGOT_PASSWORD_WINDOW_SECONDS = 15 * 60


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def check_rate_limit(key: str, limit: int, window_seconds: int) -> bool:
    current_count = redis_client.incr(key)

    if current_count == 1:
        redis_client.expire(key, window_seconds)

    return current_count <= limit


def clear_rate_limit(key: str) -> None:
    redis_client.delete(key)


@router.post("/login", response_model=LoginResponse)
def login(
    login_data: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    client_ip = get_client_ip(request)
    rate_limit_key = f"auth_login_attempts:{client_ip}"

    if not check_rate_limit(
        rate_limit_key,
        LOGIN_LIMIT,
        LOGIN_WINDOW_SECONDS,
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again later.",
        )

    login_value = login_data.login.strip()

    student = (
        db.query(Student)
        .filter(
            (Student.student_id == login_value)
            | (Student.email == login_value)
        )
        .first()
    )

    if not student or not student.password_hash:
        raise HTTPException(
            status_code=401,
            detail="Invalid login credentials",
        )

    if student.status != "ACTIVE":
        raise HTTPException(
            status_code=401,
            detail="Invalid login credentials",
        )

    if not verify_password(
        login_data.password,
        student.password_hash,
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid login credentials",
        )

    clear_rate_limit(rate_limit_key)

    session_id, _ = create_session(str(student.student_id))

    response.set_cookie(
        key="session_id",
        value=session_id,
        httponly=True,
        secure=settings.session_cookie_secure,     # SESSION_COOKIE_SECURE=false is set explicitly for local http development
        samesite="lax",
        max_age=1800,
    )

    return {"message": "Login successful"}


@router.get("/me")
def get_current_student(
    session_id: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
):
    if not session_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
        )

    session = get_session(session_id)

    if not session:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
        )

    expires_at = datetime.fromisoformat(session["expires_at"])

    if expires_at <= datetime.now(timezone.utc):
        delete_session(session_id)
        raise HTTPException(
            status_code=401,
            detail="Session expired",
        )

    student_id = session["student_id"]

    student = (
        db.query(Student)
        .filter(Student.student_id == student_id)
        .first()
    )

    if not student or student.status != "ACTIVE":
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
        )

    return {
        "student_id": str(student.student_id),
        "first_name": student.first_name,
        "last_name": student.last_name,
        "email": student.email,
    }


@router.post("/logout")
def logout(
    response: Response,
    session_id: str | None = Cookie(default=None),
):
    if session_id:
        delete_session(session_id)

    # Same attributes as at login, so browsers accept the deletion of the Secure cookie.
    response.delete_cookie(
        key="session_id",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )

    return {"message": "Logout successful"}


@router.post("/forgot-password")
def forgot_password(
    request: Request,
    password_request: ForgotPasswordRequest,
    db: Session = Depends(get_db),
):
    client_ip = get_client_ip(request)
    rate_limit_key = f"auth_forgot_password:{client_ip}"

    if not check_rate_limit(
        rate_limit_key,
        FORGOT_PASSWORD_LIMIT,
        FORGOT_PASSWORD_WINDOW_SECONDS,
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many password reset requests. Please try again later.",
        )

    student = (
        db.query(Student)
        .filter(Student.email == password_request.email.strip())
        .first()
    )

    generic_response = {
        "message": "If the email is registered, a reset link has been sent."
    }

    if not student or student.status != "ACTIVE":
        return generic_response

    issue_reset_link(db, student)     # shared with the staff-initiated setup link (app/routes/internal.py)

    return generic_response


PRIVACY_NOTICE_VERSION = "2026-12-04"  # keep equal to the version shown on the student portal's /privacy page


@router.post("/reset-password")
def reset_password(
    request: ResetPasswordRequest,
    db: Session = Depends(get_db),
):
    import hashlib

    token_hash = hashlib.sha256(
        request.token.encode()
    ).hexdigest()

    token = (
        db.query(PasswordSetupResetToken)
        .filter(
            PasswordSetupResetToken.token_hash == token_hash,
            PasswordSetupResetToken.token_type.in_(LINK_TYPES),
            PasswordSetupResetToken.used_at.is_(None),
        )
        .first()
    )

    if not token:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired reset token",
        )

    now = datetime.now(timezone.utc).replace(tzinfo=None)

    if token.expires_at <= now:
        token.used_at = now
        db.commit()

        raise HTTPException(
            status_code=400,
            detail="Invalid or expired reset token",
        )

    student = (
        db.query(Student)
        .filter(Student.student_id == token.student_id)
        .first()
    )

    if not student or student.status != "ACTIVE":
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired reset token",
        )

    # Choosing a first password (a setup link) is where the student meets the Privacy Notice, so it must be accepted there.
    if token.token_type == "PASSWORD_SETUP" and not request.accept_privacy:
        raise HTTPException(status_code=422, detail="Please accept the Privacy Notice to continue.")
    if request.accept_privacy:
        student.privacy_accepted_at = datetime.now(timezone.utc)
        student.privacy_version = PRIVACY_NOTICE_VERSION

    student.password_hash = hash_password(request.new_password)

    delete_student_sessions(str(student.student_id))

    token.used_at = now

    other_tokens = (
        db.query(PasswordSetupResetToken)
        .filter(
            PasswordSetupResetToken.student_id == student.student_id,
            PasswordSetupResetToken.token_type.in_(LINK_TYPES),
            PasswordSetupResetToken.used_at.is_(None),
            PasswordSetupResetToken.token_id != token.token_id,
        )
        .all()
    )

    for other_token in other_tokens:
        other_token.used_at = now

    db.commit()

    return {"message": "Password reset successful"}


EMAIL_CHANGE_DURATION = timedelta(hours=24)
EMAIL_CHANGE_LIMIT = 5
EMAIL_CHANGE_WINDOW_SECONDS = 15 * 60
EMAIL_TAKEN = "This email address is already used by another account."


def _session_student(session_id: str | None, db: Session) -> Student:
    session = get_session(session_id) if session_id else None
    student = db.query(Student).filter(Student.student_id == session["student_id"]).first() if session else None
    if not student or student.status != "ACTIVE":
        raise HTTPException(status_code=401, detail="Not authenticated")
    return student


@router.post("/email-change/request")
def request_email_change(
    body: EmailChangeRequest,
    session_id: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
):
    """Step 1: the signed-in student asks for a new email. Nothing changes yet: a link goes to the NEW address."""
    from app.services.email import email_enabled, send_email_change_link

    student = _session_student(session_id, db)
    if not check_rate_limit(f"auth_email_change:{student.student_id}", EMAIL_CHANGE_LIMIT, EMAIL_CHANGE_WINDOW_SECONDS):
        raise HTTPException(status_code=429, detail="Too many email change requests. Please try again later.")
    if not verify_password(body.current_password, student.password_hash):
        raise HTTPException(status_code=403, detail="Enter your current password to change your email address.")

    new_email = str(body.new_email).strip().lower()   # emails are stored lower-case everywhere
    if new_email == (student.email or "").lower():
        raise HTTPException(status_code=400, detail="That is already your email address.")
    if db.query(Student.student_id).filter(func.lower(Student.email) == new_email).first():
        raise HTTPException(status_code=409, detail=EMAIL_TAKEN)
    if not email_enabled():
        raise HTTPException(status_code=503, detail="Email is not available right now. Please try again later.")

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for old in db.query(PasswordSetupResetToken).filter(
        PasswordSetupResetToken.student_id == student.student_id,
        PasswordSetupResetToken.token_type == "EMAIL_CHANGE",
        PasswordSetupResetToken.used_at.is_(None),
    ):
        old.used_at = now
    raw_token = secrets.token_urlsafe(32)
    db.add(PasswordSetupResetToken(
        student_id=student.student_id, token_hash=hashlib.sha256(raw_token.encode()).hexdigest(), token_type="EMAIL_CHANGE",
        new_email=new_email, expires_at=now + EMAIL_CHANGE_DURATION))
    db.commit()
    # the confirm page sits next to the reset page on the student portal, so no new setting is needed
    base = settings.frontend_reset_url.rsplit("/", 1)[0]
    send_email_change_link(new_email, f"{base}/confirm-email?token={raw_token}")
    return {"message": f"We sent a confirmation link to {new_email}. Your email changes when you open it."}


@router.post("/email-change/confirm")
def confirm_email_change(body: EmailChangeConfirm, db: Session = Depends(get_db)):
    """Step 2: the link from the new address. The token is the proof; it is single use and expires."""
    from app.services.email import email_enabled, send_email_changed_notice

    bad = HTTPException(status_code=400, detail="This confirmation link is invalid or has expired.")
    token = db.query(PasswordSetupResetToken).filter(
        PasswordSetupResetToken.token_hash == hashlib.sha256(body.token.encode()).hexdigest(),
        PasswordSetupResetToken.token_type == "EMAIL_CHANGE",
        PasswordSetupResetToken.used_at.is_(None),
    ).first()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if not token or token.expires_at <= now or not token.new_email:
        raise bad
    student = db.query(Student).filter(Student.student_id == token.student_id).first()
    if not student or student.status != "ACTIVE":
        raise bad

    old_email = student.email
    student.email = token.new_email
    token.used_at = now
    for other in db.query(PasswordSetupResetToken).filter(
        PasswordSetupResetToken.student_id == student.student_id,
        PasswordSetupResetToken.token_type == "EMAIL_CHANGE",
        PasswordSetupResetToken.used_at.is_(None),
    ):
        other.used_at = now
    try:
        db.commit()
    except IntegrityError:    # someone else took the address between the request and the click
        db.rollback()
        raise HTTPException(status_code=409, detail=EMAIL_TAKEN)
    if email_enabled():
        try:
            send_email_changed_notice(old_email, student.email)
        except Exception:     # the change is done; a failed courtesy notice must not undo it
            logging.getLogger("student-auth").exception("email-changed notice to the old address failed")
    return {"message": "Your email address has been changed.", "email": student.email}
