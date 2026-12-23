#!/usr/bin/env python3
"""Send a signed "payment captured" webhook to a LOCAL Institute portal, because Razorpay cannot reach your laptop.

    RAZORPAY_WEBHOOK_SECRET=... python scripts/sign_razorpay_webhook.py ORDER_ID AMOUNT_IN_PAISE [--url http://localhost:8010]

The secret is read from the environment (never from the command line). Only localhost is allowed."""
import argparse
import hashlib
import hmac
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlparse

parser = argparse.ArgumentParser()
parser.add_argument("order_id")
parser.add_argument("amount_paise", type=int)
parser.add_argument("--url", default="http://localhost:8010")
args = parser.parse_args()
secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").split(",")[0].strip()
if not secret:
    sys.exit("Set RAZORPAY_WEBHOOK_SECRET first.")
if urlparse(args.url).hostname not in ("localhost", "127.0.0.1"):
    sys.exit("This tool only sends to localhost.")
payment = {"id": f"pay_local{uuid.uuid4().hex[:10]}", "order_id": args.order_id, "amount": args.amount_paise,
           "currency": "INR", "status": "captured"}
body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": payment}}}).encode()
request = urllib.request.Request(args.url + "/api/v1/payments/razorpay/webhook", data=body, method="POST", headers={
    "Content-Type": "application/json", "X-Razorpay-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()})
try:
    with urllib.request.urlopen(request, timeout=15) as response:
        print(response.status, response.read().decode())
except urllib.error.HTTPError as error:
    print(error.code, error.read().decode())
    sys.exit(1)
