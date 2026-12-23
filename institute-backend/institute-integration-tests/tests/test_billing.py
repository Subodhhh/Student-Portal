"""Per-student subscription billing: invoicing, access, pause, renewal, online payment, refunds, fee records, reminders."""
import hashlib
import hmac
import json
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from institute_common.billing_rules import NEXT_CLASS, paused_student_ids, year_end_date
from institute_common.config import Settings, settings
from institute_common.core.payments import PaymentGatewayError, set_gateway, valid_webhook_signature
from institute_common.core.roles import Role
from institute_common.models.academics import EnrollmentAcademicProfile
from institute_common.models.ops import BillingAdjustment, Invoice, PaymentAttempt, PaymentRecord, StudentBillingRecord
from institute_common.models.org import Enrollment
from inst_exam.services.exam_generation import resolve_audience
from inst_operations.services import billing, notices, payments

API = "/api/v1"
HOOK = f"{API}/payments/razorpay/webhook"
YEAR, NEXT = "2025-2026", "2026-2027"
SECRET = "whsec_test_value"


class FakeGateway:
    """Behaves like Razorpay for the calls we make; nothing leaves the machine."""

    def __init__(self):
        self.orders, self.captured, self.refunds, self.fail = {}, {}, [], None

    def create_order(self, amount_paise, receipt):
        order_id = f"order_{len(self.orders) + 1:06d}"
        self.orders[order_id] = amount_paise
        return order_id

    def order_payments(self, order_id):
        return self.captured.get(order_id, [])

    def refund(self, payment_id, amount_paise, request_id):
        if self.fail:
            raise self.fail
        self.refunds.append((payment_id, amount_paise, request_id))
        return f"rfnd_{len(self.refunds):06d}", "pending"


@pytest.fixture()
def gateway(monkeypatch):
    fake = FakeGateway()
    set_gateway(fake)
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_abc123")
    monkeypatch.setattr(settings, "razorpay_key_secret", "test-secret")
    monkeypatch.setattr(settings, "razorpay_webhook_secret", SECRET)
    yield fake
    set_gateway(None)


@pytest.fixture()
def people(world, make_staff):
    return {
        "super": make_staff([(Role.SUPER_ADMIN, None, None)])[1],
        "super2": make_staff([(Role.SUPER_ADMIN, None, None)])[1],
        "admin": make_staff([(Role.ADMIN, None, None)])[1],
        "owner": make_staff([(Role.PROVIDER_ADMIN, world["p1"], None)])[1],
        "other_owner": make_staff([(Role.PROVIDER_ADMIN, world["p2"], None)])[1],
        "branch": make_staff([(Role.BRANCH_ADMIN, world["p1"], world["p1b1"])])[1],
    }


def enroll(db_factory, world, student_id, *, branch="p1b1", year=YEAR, cls="11TH", status="ACTIVE"):
    with db_factory() as db:
        e = Enrollment(enrollment_id=str(uuid4()), provider_id=world[branch[:2]], branch_id=world[branch], student_id=student_id,
                       status=status)
        db.add(e)
        db.flush()
        if year:
            db.add(EnrollmentAcademicProfile(enrollment_id=e.enrollment_id, class_level=cls, academic_year=year))
        db.commit()


@pytest.fixture()
def students3(db_factory, world):
    """Three billable students: one transferred between branches (counts once); one more has no year and is not billed."""
    enroll(db_factory, world, "STU000001", status="INACTIVE")
    enroll(db_factory, world, "STU000001", branch="p1b2")
    enroll(db_factory, world, "STU000002")
    enroll(db_factory, world, "STU000003", branch="p1b2", cls="12TH")
    enroll(db_factory, world, "STU000004", year=None)


def rate(client, h, world, year=YEAR, price="800.00"):
    plan = client.post(f"{API}/billing/plans", json={"code": f"PS_{uuid4().hex[:6].upper()}", "name": "Per student", "price": price}, headers=h)
    return client.post(f"{API}/providers/{world['p1']}/subscription",
                       json={"plan_id": plan.json()["plan_id"], "starts_on": "2025-04-01", "academic_year": year}, headers=h)


def set_up_tax(client, h, world, state="27"):
    issuer = {"legal_name": "Platform Ltd", "gstin": "27ABCDE1234F1Z5", "address": "1 Main Road, Pune", "state_code": "27",
              "sac_code": "998314"}
    assert client.put(f"{API}/billing/settings", json={"gst_rate": "18.00", "issuer": issuer}, headers=h).status_code == 200
    profile = {"legal_name": "Coaching One", "address": "2 College Road, Pune", "state_code": state}
    assert client.put(f"{API}/providers/{world['p1']}/billing-profile", json=profile, headers=h).status_code == 200


def issued_invoice(client, login, people, world) -> dict:
    """An issued invoice of 3 students x 800 + 18% = 2832.00."""
    h = login(people["super"])
    assert rate(client, h, world).status_code == 201
    set_up_tax(client, h, world)
    draft = client.post(f"{API}/providers/{world['p1']}/billing/build-draft", headers=h).json()["drafts"][0]
    r = client.post(f"{API}/invoices/{draft['invoice_id']}/issue", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def signed(client, payload, secret=SECRET, raw=None):
    raw = raw if raw is not None else json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(HOOK, content=raw, headers={"X-Razorpay-Signature": signature, "Content-Type": "application/json"})


def captured(order_id, amount, payment_id="pay_000001", event="payment.captured"):
    return {"event": event, "payload": {"payment": {"entity": {"id": payment_id, "order_id": order_id, "amount": amount,
                                                             "currency": "INR", "status": "captured"}}}}


def count(db_factory, model) -> int:
    with db_factory() as db:
        return db.query(model).count()


# ------------------------------------------------------------------ invoicing

def test_draft_issue_gst_pdf_and_email(client, world, login, people, students3, db_factory, outbox):
    h = login(people["admin"])
    assert rate(client, h, world).status_code == 403                        # only Super Admin sets the price
    h = login(people["super"])
    assert rate(client, h, world).status_code == 201
    build = f"{API}/providers/{world['p1']}/billing/build-draft"
    draft = client.post(build, headers=h).json()["drafts"][0]
    assert draft["quantity"] == 3 and draft["amount"] == "2400.00" and draft["status"] == "DRAFT"
    assert client.post(build, headers=h).json()["drafts"] == []             # nobody is billed twice
    blocked = client.post(f"{API}/invoices/{draft['invoice_id']}/issue", headers=h)
    assert blocked.status_code == 409 and "gst_rate" in blocked.json()["detail"]["message"]
    set_up_tax(client, h, world)
    inv = client.post(f"{API}/invoices/{draft['invoice_id']}/issue", headers=h).json()
    assert inv["amount"] == "2832.00" and inv["tax"]["cgst"] == inv["tax"]["sgst"] == "216.00" and inv["tax"]["igst"] == "0.00"
    assert inv["invoice_number"].startswith("INV-") and inv["invoice_number"].endswith("00001") and len(inv["invoice_number"]) <= 16
    assert date.fromisoformat(inv["due_on"]) - date.today() in (timedelta(days=14), timedelta(days=15), timedelta(days=16))
    mail = [m for m in outbox if m.attachments]
    assert len(mail) == 1 and mail[0].attachments[0][1].startswith(b"%PDF")
    assert client.get(f"{API}/invoices/{inv['invoice_id']}/pdf", headers=h).content.startswith(b"%PDF")
    assert client.delete(f"{API}/invoices/{inv['invoice_id']}", headers=h).status_code == 409      # issued: never deleted
    assert client.post(f"{API}/invoices/{inv['invoice_id']}/issue", headers=h).status_code == 409
    overview = client.get(f"{API}/billing/overview", headers=h).json()
    assert [r["outstanding"] for r in overview if r["provider_id"] == str(world["p1"])] == ["2832.00"]
    missing = client.get(f"{API}/providers/{world['p1']}/billing/incomplete-enrollments", headers=h).json()
    assert missing["student_ids"] == ["STU000004"]


def test_other_state_uses_igst_and_new_students_go_on_a_new_draft(client, world, login, people, students3, db_factory):
    h = login(people["super"])
    rate(client, h, world)
    set_up_tax(client, h, world, state="29")
    build = f"{API}/providers/{world['p1']}/billing/build-draft"
    draft = client.post(build, headers=h).json()["drafts"][0]
    inv = client.post(f"{API}/invoices/{draft['invoice_id']}/issue", headers=h).json()
    assert inv["tax"]["igst"] == "432.00" and inv["tax"]["cgst"] == "0.00"
    enroll(db_factory, world, "STU000005")
    assert client.post(build, headers=h).json()["drafts"][0]["amount"] == "800.00"


def test_gst_rounding():
    assert billing.gst_split(Decimal("0.55"), Decimal("18"), True) == {"cgst": Decimal("0.05"), "sgst": Decimal("0.05"), "igst": Decimal("0.00")}


# ------------------------------------------------------------------ access

def test_who_can_see_and_do_what(client, world, login, people, students3):
    inv = issued_invoice(client, login, people, world)
    iid, p1 = inv["invoice_id"], world["p1"]
    h = login(people["branch"])
    assert client.get(f"{API}/providers/{p1}/invoices", headers=h).status_code == 200
    assert client.get(f"{API}/invoices/{iid}", headers=h).status_code == 200
    assert client.get(f"{API}/providers/{world['p2']}/invoices", headers=h).status_code == 403
    assert client.post(f"{API}/invoices/{iid}/pay-online", headers=h).status_code == 404
    assert client.get(f"{API}/billing/overview", headers=h).status_code == 403
    h = login(people["other_owner"])
    assert client.get(f"{API}/invoices/{iid}", headers=h).status_code == 404
    assert client.get(f"{API}/invoices/{iid}/pdf", headers=h).status_code == 404
    h = login(people["admin"])
    assert client.get(f"{API}/billing/overview", headers=h).status_code == 403


def test_institute_cannot_change_its_own_pause_rules(client, world, login, people):
    rules = f"{API}/providers/{world['p1']}/billing-rules"
    h = login(people["owner"])
    assert client.put(rules, json={"pause_exempt": True, "reason": "please"}, headers=h).status_code == 403
    for key in ("billing.pause_exempt", "billing.pause_grace_days", "billing.profile"):       # the general settings door too
        r = client.put(f"{API}/settings/providers/{world['p1']}", json={"key": key, "value": True}, headers=h)
        assert r.status_code == 422
    h = login(people["admin"])
    assert client.put(rules, json={"pause_exempt": True, "reason": "please"}, headers=h).status_code == 403
    assert client.put(rules, json={"academic_year_end": "02-30"}, headers=h).status_code == 422
    assert client.put(rules, json={"academic_year_end": "04-30"}, headers=h).json()["academic_year_end"] == "04-30"
    h = login(people["super"])
    assert client.put(rules, json={"pause_exempt": True}, headers=h).status_code == 422                    # reason needed
    assert client.put(rules, json={"pause_exempt": True, "reason": "agreed in contract"}, headers=h).json()["pause_exempt"] is True


# ------------------------------------------------------------------ pause

def test_year_helpers():
    assert year_end_date(YEAR) == date(2026, 3, 31) and year_end_date("2027-2028", "02-29") == date(2028, 2, 29)
    assert NEXT_CLASS["11TH"] == ("12TH", True) and NEXT_CLASS["12TH"] == ("DROPPER", False)


def test_pause_after_grace_only(db_factory, world, students3):
    p1, ids = world["p1"], ["STU000001", "STU000002", "STU000004"]
    last_day = date(2026, 3, 31) + timedelta(days=90)
    with db_factory() as db:
        assert paused_student_ids(db, p1, ids, today=last_day) == set()
        assert paused_student_ids(db, p1, ids, today=last_day + timedelta(days=1)) == {"STU000001", "STU000002"}   # 4 has no year


def test_paused_students_are_left_out_of_new_tests_even_when_listed(db_factory, world, students3):
    enroll(db_factory, world, "STU000009", year="2090-2091")
    enroll(db_factory, world, "STU000008", year="2000-2001")
    report: dict = {}
    with db_factory() as db:
        rows = resolve_audience(db, world["p1"], world["p1b1"], "STUDENTS", [], ["STU000008", "STU000009"], report=report)
    assert [r[0] for r in rows] == ["STU000009"] and report["excluded_not_renewed"] == {"STU000008"}


# ------------------------------------------------------------------ renewal

def test_renewal_request_then_confirmation(client, world, login, people, students3, db_factory):
    p1 = world["p1"]
    h = login(people["owner"])
    found = {c["student_id"]: c for c in client.get(f"{API}/providers/{p1}/renewals/candidates?academic_year={YEAR}", headers=h).json()}
    assert found["STU000002"]["to_class"] == "12TH" and found["STU000002"]["selected"] is True
    assert found["STU000003"]["to_class"] == "DROPPER" and found["STU000003"]["selected"] is False
    body = {"academic_year": YEAR, "students": [{"student_id": "STU000002", "class_level": "12TH"}]}
    r = client.post(f"{API}/providers/{p1}/renewal-requests", json=body, headers=h)
    assert r.status_code == 201, r.text
    rid = r.json()["request_id"]
    assert client.post(f"{API}/providers/{p1}/renewal-requests", json=body, headers=h).status_code == 422      # already pending
    assert client.post(f"{API}/renewal-requests/{rid}/confirm", json={}, headers=h).status_code == 403
    assert count(db_factory, Enrollment) == 5                                                                  # submitting changes nothing
    h = login(people["branch"])
    assert client.post(f"{API}/providers/{p1}/renewal-requests", json=body, headers=h).status_code == 403
    assert {c["student_id"] for c in client.get(f"{API}/providers/{p1}/renewals/candidates?academic_year={YEAR}", headers=h).json()} == {"STU000002"}
    h = login(people["admin"])
    assert client.post(f"{API}/renewal-requests/{rid}/confirm", json={}, headers=h).json()["detail"]["code"] == "NO_SUBSCRIPTION_FOR_YEAR"
    h = login(people["super"])
    rate(client, h, world, year=NEXT)
    done = client.post(f"{API}/renewal-requests/{rid}/confirm", json={}, headers=h)
    assert done.status_code == 200 and done.json()["status"] == "CONFIRMED", done.text
    assert client.post(f"{API}/renewal-requests/{rid}/confirm", json={}, headers=h).status_code == 409
    with db_factory() as db:
        rows = {(e.status, pr.academic_year, pr.class_level) for e, pr in db.query(Enrollment, EnrollmentAcademicProfile)
                .join(EnrollmentAcademicProfile, EnrollmentAcademicProfile.enrollment_id == Enrollment.enrollment_id)
                .filter(Enrollment.student_id == "STU000002")}
        assert rows == {("INACTIVE", YEAR, "11TH"), ("ACTIVE", NEXT, "12TH")}
        assert db.query(StudentBillingRecord).filter_by(academic_year=NEXT).count() == 1
        assert db.query(Invoice).filter_by(academic_year=NEXT, status="DRAFT").one().amount == Decimal("800.00")


# ------------------------------------------------------------------ online payment

def test_pay_online_and_webhook(client, world, login, people, students3, gateway, db_factory):
    inv = issued_invoice(client, login, people, world)
    url = f"{API}/invoices/{inv['invoice_id']}/pay-online"
    h = login(people["owner"])
    assert client.post(url, json={"amount": 1}, headers=h).status_code == 422            # the browser cannot choose the amount
    order = client.post(url, headers=h).json()
    assert order["amount"] == 283200 and "secret" not in json.dumps(order)
    assert client.post(url, headers=h).json()["order_id"] == order["order_id"]           # second click: same order
    assert len(gateway.orders) == 1
    good = captured(order["order_id"], 283200)
    assert client.post(HOOK, json=good).status_code == 400                               # unsigned
    assert signed(client, good, secret="wrong").status_code == 400
    raw = json.dumps(good).encode()
    signature = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    assert client.post(HOOK, content=raw + b" ", headers={"X-Razorpay-Signature": signature}).status_code == 400    # altered
    assert signed(client, captured(order["order_id"], 100)).json()["status"] == "MISMATCH"
    assert signed(client, captured("order_nope99", 283200)).json()["status"] == "UNKNOWN_ORDER"
    assert count(db_factory, PaymentRecord) == 0
    assert signed(client, good).json()["status"] == "APPLIED"
    assert signed(client, good).json()["status"] == "DUPLICATE"
    assert signed(client, captured(order["order_id"], 283200, event="order.paid")).json()["status"] == "DUPLICATE"
    assert count(db_factory, PaymentRecord) == 1
    h = login(people["owner"])
    assert client.get(f"{API}/invoices/{inv['invoice_id']}", headers=h).json()["status"] == "PAID"
    assert client.post(url, headers=h).status_code == 409


def test_webhook_rejects_oversize_and_bad_bodies(client, gateway):
    assert client.post(HOOK, content=b"x" * 70_000).status_code == 413
    assert signed(client, None, raw=b"not json").status_code == 400
    assert signed(client, None, raw=b"[1]").status_code == 400
    assert signed(client, {"event": "payment.captured", "payload": "nonsense"}).status_code == 200


def test_check_and_reconcile_work_without_a_webhook(client, world, login, people, students3, gateway, db_factory):
    inv = issued_invoice(client, login, people, world)
    h = login(people["owner"])
    order = client.post(f"{API}/invoices/{inv['invoice_id']}/pay-online", headers=h).json()
    check = f"{API}/payment-attempts/{order['attempt_id']}/check"
    assert client.post(check, headers=h).json()["status"] == "CREATED"
    gateway.captured[order["order_id"]] = [captured(order["order_id"], 283200)["payload"]["payment"]["entity"]]
    with db_factory() as db:                                        # make the attempt old enough for the safety net
        attempt = db.query(PaymentAttempt).one()
        attempt.created_at = attempt.created_at - timedelta(hours=1)
        db.commit()
    assert client.post(check, headers=h).json()["invoice"]["status"] == "PAID"
    with db_factory() as db:
        assert payments.reconcile(db) == 0
    assert count(db_factory, PaymentRecord) == 1


def test_online_payment_switched_off_without_keys(client, world, login, people, students3):
    inv = issued_invoice(client, login, people, world)
    h = login(people["owner"])
    assert client.post(f"{API}/invoices/{inv['invoice_id']}/pay-online", headers=h).status_code == 503
    assert client.post(HOOK, content=b"{}").status_code == 503


def test_live_key_needs_explicit_switch():
    with pytest.raises(ValueError):
        Settings(database_url="sqlite://", razorpay_key_id="rzp_live_abc")


def test_signature_secret_rotation():
    body = b"{}"
    old = hmac.new(b"old", body, hashlib.sha256).hexdigest()
    assert valid_webhook_signature(body, old, "new, old") and not valid_webhook_signature(body, old, "new")
    assert not valid_webhook_signature(body, "é", "new") and not valid_webhook_signature(body, None, "new")


# ------------------------------------------------------------------ refunds

def paid_online(client, login, people, world) -> tuple[dict, str]:
    inv = issued_invoice(client, login, people, world)
    h = login(people["owner"])
    order = client.post(f"{API}/invoices/{inv['invoice_id']}/pay-online", headers=h).json()
    signed(client, captured(order["order_id"], 283200))
    h = login(people["super"])
    return inv, client.get(f"{API}/invoices/{inv['invoice_id']}", headers=h).json()["payments"][0]["payment_id"]


def test_only_a_super_admin_approves_a_refund_even_their_own(client, world, login, people, students3, gateway, db_factory):
    inv, payment_id = paid_online(client, login, people, world)
    url = f"{API}/invoices/{inv['invoice_id']}/refund-requests"
    body = {"payment_id": payment_id, "amount": "832.00", "reason": "student left"}
    h = login(people["owner"])
    assert client.post(url, json=body, headers=h).status_code == 403
    h = login(people["super"])
    own = client.post(url, json=body, headers=h).json()["request_id"]
    assert client.post(url, json={**body, "amount": "2500.00"}, headers=h).status_code == 409       # more than what is left
    h = login(people["admin"])
    assert client.post(f"{API}/refund-requests/{own}/approve", headers=h).status_code == 403
    h = login(people["super"])                                                                       # the requester
    approve = f"{API}/refund-requests/{own}/approve"
    assert client.post(approve, headers=h).json()["status"] == "PROCESSING"
    assert client.post(approve, headers=h).status_code == 409 and len(gateway.refunds) == 1
    assert count(db_factory, BillingAdjustment) == 0                                                # not done until Razorpay says so
    done = {"event": "refund.processed", "payload": {"refund": {"entity": {"amount": 83200, "notes": {"request_id": own}}}}}
    assert signed(client, done).json()["status"] == "APPLIED"
    signed(client, done)
    assert count(db_factory, BillingAdjustment) == 1
    h = login(people["super"])
    view = client.get(f"{API}/invoices/{inv['invoice_id']}", headers=h).json()
    assert view["refunded"] == "832.00" and view["balance"] == "832.00" and view["status"] == "PARTIALLY_PAID"


def test_unclear_gateway_answer_can_be_retried_a_clear_no_cannot(client, world, login, people, students3, gateway):
    inv, payment_id = paid_online(client, login, people, world)
    h = login(people["admin"])
    url = f"{API}/invoices/{inv['invoice_id']}/refund-requests"
    rid = client.post(url, json={"payment_id": payment_id, "amount": "100.00", "reason": "student left"}, headers=h).json()["request_id"]
    h = login(people["super"])
    approve = f"{API}/refund-requests/{rid}/approve"
    gateway.fail = PaymentGatewayError("timeout")
    assert client.post(approve, headers=h).status_code == 502
    assert client.post(f"{API}/refund-requests/{rid}/reject", headers=h).status_code == 409          # money may already have moved
    gateway.fail = None
    assert client.post(approve, headers=h).status_code == 200 and gateway.refunds[0][2] == rid        # same idempotency key
    gateway.fail = PaymentGatewayError("refused", refused=True)
    h = login(people["admin"])
    rid2 = client.post(url, json={"payment_id": payment_id, "amount": "100.00", "reason": "student left"}, headers=h).json()["request_id"]
    h = login(people["super"])
    assert client.post(f"{API}/refund-requests/{rid2}/approve", headers=h).status_code == 502
    assert {r["request_id"]: r["status"] for r in client.get(f"{API}/refund-requests", headers=h).json()}[rid2] == "FAILED"


def test_an_unclear_refund_is_never_turned_into_a_manual_one(client, world, login, people, students3, gateway):
    inv, payment_id = paid_online(client, login, people, world)
    h = login(people["admin"])
    request_id = client.post(f"{API}/invoices/{inv['invoice_id']}/refund-requests",
                             json={"payment_id": payment_id, "amount": "10.00", "reason": "student left"}, headers=h).json()["request_id"]
    h = login(people["super"])
    gateway.fail = PaymentGatewayError("timed out")
    assert client.post(f"{API}/refund-requests/{request_id}/approve", headers=h).status_code == 502
    set_gateway(None)                                       # online refunds are now unavailable (keys removed)
    settings.razorpay_key_id = ""                           # restored by the gateway fixture's monkeypatch
    r = client.post(f"{API}/refund-requests/{request_id}/approve", headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "CHECK_GATEWAY"


def test_offline_payment_is_refunded_by_hand(client, world, login, people, students3):
    inv = issued_invoice(client, login, people, world)
    h = login(people["admin"])
    paid = client.post(f"{API}/invoices/{inv['invoice_id']}/payments",
                       json={"amount": "2832.00", "method": "BANK_TRANSFER", "external_reference": "UTR999"},
                       headers={**h, "Idempotency-Key": "offline-0001"})
    assert paid.status_code == 201
    payment_id = client.get(f"{API}/invoices/{inv['invoice_id']}", headers=h).json()["payments"][0]["payment_id"]
    rid = client.post(f"{API}/invoices/{inv['invoice_id']}/refund-requests",
                      json={"payment_id": payment_id, "amount": "100.00", "reason": "paid twice"}, headers=h).json()["request_id"]
    h = login(people["super"])
    assert client.post(f"{API}/refund-requests/{rid}/approve", headers=h).json()["status"] == "MANUAL"
    done = client.post(f"{API}/refund-requests/{rid}/manual-complete", json={"reference": "UTR-BACK-1"}, headers=h)
    assert done.json()["status"] == "PROCESSED"


# ------------------------------------------------------------------ per-student fee records and reminders

def test_student_fees_follow_payment_order(client, world, login, people, students3):
    inv = issued_invoice(client, login, people, world)
    h = login(people["admin"])
    client.post(f"{API}/invoices/{inv['invoice_id']}/payments",
                json={"amount": "1888.00", "method": "BANK_TRANSFER", "external_reference": "UTR1"},
                headers={**h, "Idempotency-Key": "offline-0002"})
    url = f"{API}/providers/{world['p1']}/student-fees?academic_year={YEAR}"
    h = login(people["owner"])
    rows = client.get(url, headers=h).json()["items"]
    assert [r["status"] for r in rows] == ["PAID", "PAID", "AWAITING_PAYMENT"] and rows[0]["fee"] == "944.00"
    receipt = f"{API}/providers/{world['p1']}/students/{{}}/receipt.pdf?academic_year={YEAR}"
    assert client.get(receipt.format(rows[0]["student_id"]), headers=h).content.startswith(b"%PDF")
    assert client.get(receipt.format(rows[2]["student_id"]), headers=h).status_code == 404
    h = login(people["branch"])
    assert {r["student_id"] for r in client.get(url, headers=h).json()["items"]} == {"STU000002"}
    assert client.get(receipt.format("STU000001"), headers=h).status_code == 404


def test_payment_reminders_once_per_step(client, world, login, people, students3, db_factory):
    inv = issued_invoice(client, login, people, world)
    due = date.fromisoformat(inv["due_on"])
    with db_factory() as db:
        sent = [notices.send_payment_reminders(db, due - timedelta(days=d)) for d in (15, 14, 7, 3, 1, 0, 0, -1)]
    assert sent == [1, 0, 1, 1, 1, 1, 0, 0]


def test_another_institute_cannot_reach_a_payment_or_ask_for_refunds(client, world, login, people, students3, gateway):
    inv = issued_invoice(client, login, people, world)
    h = login(people["owner"])
    attempt = client.post(f"{API}/invoices/{inv['invoice_id']}/pay-online", headers=h).json()["attempt_id"]
    h = login(people["other_owner"])
    assert client.post(f"{API}/invoices/{inv['invoice_id']}/pay-online", headers=h).status_code in (403, 404)
    assert client.post(f"{API}/payment-attempts/{attempt}/check", headers=h).status_code in (403, 404)
    for who in ("other_owner", "owner", "branch"):
        r = client.post(f"{API}/invoices/{inv['invoice_id']}/refund-requests",
                        json={"payment_id": str(uuid4()), "amount": "1.00", "reason": "not mine"}, headers=login(people[who]))
        assert r.status_code == 403, who


def test_too_many_payment_orders_are_stopped(client, world, login, people, students3, gateway, db_factory):
    inv = issued_invoice(client, login, people, world)
    with db_factory() as db:
        for n in range(10):
            db.add(PaymentAttempt(invoice_id=UUID(inv["invoice_id"]), order_id=f"order_old{n}", amount=1, status="EXPIRED",
                                  created_by=uuid4()))
        db.commit()
    r = client.post(f"{API}/invoices/{inv['invoice_id']}/pay-online", headers=login(people["owner"]))
    assert r.status_code == 429 and gateway.orders == {}


def test_a_price_can_be_set_without_creating_a_plan_first(client, world, login, people):
    h = login(people["super"])
    body = {"academic_year": "2026-2027", "unit_price": "800.00", "starts_on": "2026-04-01"}
    url = f"{API}/providers/{world['p1']}/subscription"
    assert client.post(url, json=body, headers=h).status_code == 201
    assert client.post(url, json={**body, "unit_price": "900.00"}, headers=h).status_code == 201     # the shared plan is reused
    assert client.get(url, headers=h).json()["per_student"] == [{"academic_year": "2026-2027", "unit_price": "900.00"}]
    assert client.post(url, json={"starts_on": "2026-04-01"}, headers=h).status_code == 422
