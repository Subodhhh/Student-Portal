import hashlib
import secrets
from datetime import datetime, timedelta, timezone


TOKEN_DURATION = timedelta(minutes=30)            # forgot-password link
SETUP_TOKEN_DURATION = timedelta(hours=24)        # staff-initiated first-password link (onboarding, e.g. after a bulk import)
LINK_TYPES = ("PASSWORD_RESET", "PASSWORD_SETUP")  # both set a password through POST /reset-password


def generate_reset_token(setup: bool = False) -> tuple[str, str, datetime]:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    expires_at = datetime.now(timezone.utc) + (SETUP_TOKEN_DURATION if setup else TOKEN_DURATION)

    return raw_token, token_hash, expires_at

def issue_reset_link(db, student, setup: bool = False) -> datetime:
    """Invalidate the student's unused reset tokens, store a new one (hash only) and send the link. Shared by the public
    forgot-password endpoint and the staff-initiated setup link. Returns the new token's expiry (UTC)."""
    from app.config import settings
    from app.models.password_reset_token import PasswordSetupResetToken
    from app.services.email import email_enabled, send_password_reset_email

    now = datetime.now(timezone.utc)
    old_tokens = (
        db.query(PasswordSetupResetToken)
        .filter(
            PasswordSetupResetToken.student_id == student.student_id,
            PasswordSetupResetToken.token_type.in_(LINK_TYPES),
            PasswordSetupResetToken.used_at.is_(None),
            PasswordSetupResetToken.expires_at > now.replace(tzinfo=None),
        )
        .all()
    )
    for token in old_tokens:
        token.used_at = now.replace(tzinfo=None)
    raw_token, token_hash, expires_at = generate_reset_token(setup)
    db.add(PasswordSetupResetToken(student_id=student.student_id, token_hash=token_hash,
                                   token_type="PASSWORD_SETUP" if setup else "PASSWORD_RESET",
                                   expires_at=expires_at.replace(tzinfo=None)))
    db.commit()
    if email_enabled():
        send_password_reset_email(recipient_email=student.email, reset_url=f"{settings.frontend_reset_url}?token={raw_token}", setup=setup)
    return expires_at
