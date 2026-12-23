# Student-fee billing: try it with Razorpay's test mode

Test mode moves no real money. Keys start with `rzp_test_`. A live key is refused unless `PAYMENTS_LIVE=true`.

## 1. Get test keys
1. Sign up at https://dashboard.razorpay.com and switch to **Test Mode**.
2. Account & Settings -> API Keys -> generate. The secret is shown once.
3. Account & Settings -> Payment capture: choose **automatic capture** (an uncaptured payment is never counted).

## 2. Configure (untracked file only)
In `deploy/institute/institute.env` (never commit it, never paste keys into chat or tickets):

    RAZORPAY_KEY_ID=rzp_test_...
    RAZORPAY_KEY_SECRET=...
    RAZORPAY_WEBHOOK_SECRET=<a long random string you choose>
    PAYMENTS_LIVE=false

## 3. Start
Back up the database, run the operations migration (`alembic upgrade head` in `institute-operations-service`,
with the migration role and `DB_SCHEMA=institute`), then:

    docker compose up -d --build institute-operations-service institute-operations-worker institute-enrollment-service institute-exam-service institute-gateway institute-portal-frontend

## 4. Walk through it (http://localhost:8081)
1. Super Admin: Billing -> Billing settings. Fill in your company, the GST rate, the institute's details and the price per student.
2. Billing -> Invoices -> "Update draft from enrollments" -> open the draft -> "Issue invoice".
3. Institute Admin: open the invoice -> "Pay online". Use Razorpay's test card or test UPI id from
   https://razorpay.com/docs/payments/payments/test-card-details/
4. The invoice turns PAID once our server has confirmed the payment with Razorpay.

## 5. Webhook
Razorpay cannot call `localhost`. "Pay online" still works, because the server asks Razorpay after the window closes and the
worker re-checks open attempts every 5 minutes. To exercise the webhook locally (order id is in the browser's network tab):

    RAZORPAY_WEBHOOK_SECRET=... python scripts/sign_razorpay_webhook.py order_XXXX 94400

A forged "captured" message like this is exactly why the webhook secret must stay private.

On a public host, add a webhook in the dashboard:
`https://<host>/institute/api/v1/payments/razorpay/webhook`, events `payment.captured`, `order.paid`,
`refund.processed`, `refund.failed`, with the same secret.

## Refunds
A Platform Admin or Super Admin requests; only a Super Admin approves, including their own request. Online payments up to 180 days old go back through Razorpay; anything
else is sent by bank transfer and then marked "Money sent". Refunds need balance in the Razorpay account.

## Before going live
- Razorpay KYC done, live keys and a **new** webhook secret in the secret manager, `PAYMENTS_LIVE=true` in production only.
- HTTPS only; two-factor login on the Razorpay dashboard; limit who can see the keys.
- Accountant confirms the GST rate, SAC code and invoice wording.
- Each week, compare Razorpay settlements with the payments recorded here.
- An independent penetration test of the payment pages and webhook. No system is 100% secure.
- If a key leaks: regenerate it in the dashboard at once, update the secret, restart the operations service and worker.
