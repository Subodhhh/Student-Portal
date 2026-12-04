import logging

from app.config import settings

log = logging.getLogger("student-auth.email")


def email_enabled() -> bool:
    if settings.email_backend == "console":
        return True
    return bool(settings.resend_api_key and settings.email_from)


def send_password_reset_email(
    recipient_email: str,
    reset_url: str,
    setup: bool = False,
) -> None:
    if settings.email_backend == "console":
        # Development only (enforced in config): there is no email provider, so the link is written to the service log.
        log.warning("[DEV EMAIL] password %s link for %s: %s", "setup" if setup else "reset", recipient_email, reset_url)
        return

    import resend

    resend.api_key = settings.resend_api_key

    subject, intro, valid = (
        ("Set your password", "Your institute has created your student account. Set your password to sign in.", "24 hours") if setup
        else ("Reset your password", "We received a request to reset your password.", "30 minutes"))
    resend.Emails.send(
        {
            "from": settings.email_from,
            "to": [recipient_email],
            "subject": subject,
            "html": f"""
                <p>Hello,</p>
                <p>{intro}</p>
                <p>
                    <a href="{reset_url}">{subject}</a>
                </p>
                <p>This link expires in {valid}.</p>
                <p>If you did not expect this, you can ignore this email.</p>
            """,
        }
    )
