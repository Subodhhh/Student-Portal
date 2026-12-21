"""Email change through the real endpoints (in-memory SQLite, fake Redis): nothing moves until the link sent to the NEW address is opened."""
import re
from datetime import datetime, timedelta, timezone

from app import auth as auth_module
from app.models.password_reset_token import PasswordSetupResetToken
from app.models.student import Student
from app.services.password import hash_password
from tests.test_password_reset import env  # noqa: F401  (fixture: client, session factory, sent mails)

PW = "Old-password-123"


def _setup(env, monkeypatch):
    client, Session, _ = env
    links, notices = [], []
    monkeypatch.setattr("app.services.email.send_email_change_link", lambda to, url: links.append((to, url)))
    monkeypatch.setattr("app.services.email.send_email_changed_notice", lambda old, new: notices.append((old, new)))
    sid, _ = auth_module.create_session("STU000001")
    client.cookies.set("session_id", sid)
    return client, Session, links, notices


def _ask(client, email="New@Example.com", pw=PW):
    return client.post("/auth/email-change/request", json={"new_email": email, "current_password": pw})


def _token(links):
    return re.search(r"token=([A-Za-z0-9_\-]+)", links[-1][1]).group(1)


def test_email_moves_only_after_the_link_is_opened_and_the_old_address_is_told(env, monkeypatch):
    client, Session, links, notices = _setup(env, monkeypatch)
    assert _ask(client).status_code == 200
    assert links[-1][0] == "new@example.com" and "/confirm-email?token=" in links[-1][1]
    assert Session().query(Student).one().email == "asha@example.com"          # not yet
    r = client.post("/auth/email-change/confirm", json={"token": _token(links)})
    assert r.status_code == 200 and r.json()["email"] == "new@example.com"
    assert Session().query(Student).one().email == "new@example.com"
    assert notices == [("asha@example.com", "new@example.com")]
    assert client.post("/auth/email-change/confirm", json={"token": _token(links)}).status_code == 400   # single use


def test_request_needs_a_session_the_right_password_and_a_free_address(env, monkeypatch):
    client, Session, links, _ = _setup(env, monkeypatch)
    assert _ask(client, pw="wrong").status_code == 403
    assert _ask(client, email="ASHA@example.com").status_code == 400            # same as today's
    db = Session()
    db.add(Student(student_id="STU000002", first_name="B", last_name="C", email="taken@example.com", password_hash=hash_password(PW), status="ACTIVE"))
    db.commit()
    assert _ask(client, email="Taken@Example.com").status_code == 409
    assert links == []
    client.cookies.clear()
    assert _ask(client).status_code == 401


def test_expired_unknown_and_superseded_links_are_refused(env, monkeypatch):
    client, Session, links, _ = _setup(env, monkeypatch)
    assert client.post("/auth/email-change/confirm", json={"token": "nope"}).status_code == 400
    _ask(client, "one@example.com")
    first = _token(links)
    _ask(client, "two@example.com")                                              # a newer request cancels the older link
    assert client.post("/auth/email-change/confirm", json={"token": first}).status_code == 400
    db = Session()
    db.query(PasswordSetupResetToken).filter(PasswordSetupResetToken.used_at.is_(None)).one().expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
    db.commit()
    assert client.post("/auth/email-change/confirm", json={"token": _token(links)}).status_code == 400
    assert Session().query(Student).one().email == "asha@example.com"


def test_an_email_change_link_cannot_reset_a_password(env, monkeypatch):
    client, _, links, _ = _setup(env, monkeypatch)
    _ask(client)
    r = client.post("/auth/reset-password", json={"token": _token(links), "new_password": "Another-pass-123"})
    assert r.status_code == 400
