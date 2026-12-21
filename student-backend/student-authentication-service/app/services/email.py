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


def _send(recipient_email: str, subject: str, body_html: str, dev_note: str) -> None:
    if settings.email_backend == "console":
        log.warning("[DEV EMAIL] %s", dev_note)
        return

    import resend

    resend.api_key = settings.resend_api_key
    resend.Emails.send({"from": settings.email_from, "to": [recipient_email], "subject": subject, "html": body_html})


def send_email_change_link(recipient_email: str, confirm_url: str) -> None:
    """To the NEW address: opening the link is what moves the student's account to it."""
    _send(
        recipient_email,
        "Confirm your new email address",
        f"""<p>Hello,</p>
            <p>We received a request to use this address for your student account.</p>
            <p><a href="{confirm_url}">Confirm new email address</a></p>
            <p>This link expires in 24 hours.</p>
            <p>If you did not expect this, you can ignore this email: nothing changes until the link is opened.</p>""",
        f"email change link for {recipient_email}: {confirm_url}",
    )


def send_email_changed_notice(old_email: str, new_email: str) -> None:
    """To the OLD address, after the change: lets the real owner notice an account takeover."""
    _send(
        old_email,
        "Your email address was changed",
        f"""<p>Hello,</p>
            <p>The email address on your student account was changed to {new_email}. From now on you sign in with the new address.</p>
            <p>If this was not you, reset your password straight away and contact your institute.</p>""",
        f"email changed notice to {old_email}: now {new_email}",
    )
