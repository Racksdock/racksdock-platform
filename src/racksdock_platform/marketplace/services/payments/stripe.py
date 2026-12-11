"""Cards through Stripe: a hosted Checkout page per deposit, and its webhook to learn the outcome.

Two checks before any credit: the webhook's signature (HMAC-SHA256 over "<timestamp>.<raw body>" with the endpoint's signing
secret, at most five minutes old), and a fresh read of the Checkout Session from Stripe's API with our key, so a forged or
replayed body can never credit on its own. Card numbers never reach the platform.
Settings: RACKSDOCK_STRIPE_API_KEY (the secret key, or a restricted key that may write Checkout Sessions) and
RACKSDOCK_STRIPE_WEBHOOK_SECRET (the "whsec_..." signing secret of the webhook endpoint that sends the events in EVENTS).
A test key takes test cards, which cost nothing: card payments are then open only to the accounts named in
RACKSDOCK_STRIPE_TEST_EMAILS, and to nobody while that is empty."""
from __future__ import annotations

import hashlib
import hmac
import re
import time

import httpx

API_URL = "https://api.stripe.com"
API_VERSION = "2026-11-18.endive"  # the request and response shapes this module was written against
SIG_HEADER = "stripe-signature"
TOLERANCE_S = 300  # a signed webhook older than this is refused (a replay)
CHECKOUT_TTL_S = 2 * 3600  # an unpaid checkout page closes after this (Stripe allows 30 minutes to 24 hours)
# the events the webhook endpoint must send; every other event is acknowledged and ignored
EVENTS = ("checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.async_payment_failed", "checkout.session.expired")
SESSION_ID = re.compile(r"^cs_[A-Za-z0-9_]+$")


def sign(secret: str, raw: bytes, t: int) -> str:
    """The signature header Stripe sends for the body `raw` at time `t`."""
    mac = hmac.new(secret.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


class Stripe:
    name = "stripe"

    def __init__(self, api_key: str, webhook_secret: str, request=None):
        self.api_key, self.webhook_secret = api_key, webhook_secret
        self._request = request or self._http  # (method, path, form, idempotency key) -> dict; replaced in tests

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.webhook_secret)

    @property
    def test_mode(self) -> bool:
        """True for a test or sandbox key (sk_test_..., rk_test_...): its checkouts take test cards and move no money."""
        return "_test_" in self.api_key[:8]

    def _http(self, method: str, path: str, form: dict | None = None, idempotency_key: str | None = None) -> dict:
        headers = {"Stripe-Version": API_VERSION}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        r = httpx.request(method, API_URL + path, data=form, auth=(self.api_key, ""), headers=headers, timeout=20)
        if r.status_code >= 400:
            try:
                reason = str(r.json()["error"]["message"])
            except Exception:
                reason = r.text[:200]
            raise RuntimeError(f"Stripe answered {r.status_code}: {reason}")
        return r.json()

    def create_session(self, deposit_id: str, cents: int, description: str, success_url: str, cancel_url: str, now: float | None = None) -> dict:
        """The hosted checkout for one deposit: {'id', 'url', ...}. One line, in US dollars, paid once."""
        form = {"mode": "payment", "client_reference_id": deposit_id, "metadata[deposit_id]": deposit_id,
                "payment_intent_data[metadata][deposit_id]": deposit_id, "payment_intent_data[description]": description,
                "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": "usd", "line_items[0][price_data][unit_amount]": str(cents),
                "line_items[0][price_data][product_data][name]": description,
                "adaptive_pricing[enabled]": "false",  # US dollars for every customer: what is paid is what is credited
                "expires_at": str(int(now if now is not None else time.time()) + CHECKOUT_TTL_S),
                "success_url": success_url, "cancel_url": cancel_url}
        return self._request("POST", "/v1/checkout/sessions", form, deposit_id)  # the deposit id as idempotency key: a retry opens no second checkout

    def session(self, session_id: str) -> dict:
        if not SESSION_ID.match(session_id):
            raise ValueError("not a Checkout Session id")
        return self._request("GET", f"/v1/checkout/sessions/{session_id}", None, None)

    def expire(self, session_id: str) -> dict:
        """Close a checkout that was not paid (Stripe refuses for one that was)."""
        if not SESSION_ID.match(session_id):
            raise ValueError("not a Checkout Session id")
        return self._request("POST", f"/v1/checkout/sessions/{session_id}/expire", None, None)

    def verify(self, raw: bytes, header: str | None, now: float | None = None) -> bool:
        if not (header and self.webhook_secret):
            return False
        t, sent = "", []
        for part in header.split(","):
            k, _, v = part.strip().partition("=")
            if k == "t":
                t = v
            elif k == "v1":
                sent.append(v)
        if not (t.isdigit() and sent) or abs((now if now is not None else time.time()) - int(t)) > TOLERANCE_S:
            return False
        want = sign(self.webhook_secret, raw, int(t)).rpartition("v1=")[2]
        return any(hmac.compare_digest(want, s) for s in sent)  # Stripe sends one v1 per active secret while a secret is rolled

    @staticmethod
    def outcome(session: dict, event: str = "") -> tuple[str, int, str]:
        """(deposit status, cents paid, note) from a Checkout Session read from the API; `event` is the webhook event that asked."""
        if session.get("payment_status") == "paid":
            if session.get("currency") != "usd":
                return "confirming", 0, f"paid in {str(session.get('currency') or '?').upper()}, not US dollars; the operator adds these credits by hand"
            cents = int(session.get("amount_subtotal") or 0)
            return "credited", cents, f"${cents / 100:.2f} by card via Stripe"
        if session.get("status") == "expired":
            return "expired", 0, "checkout closed before payment"
        if event == "checkout.session.async_payment_failed":
            return "failed", 0, "the payment failed"
        if session.get("status") == "complete":
            return "confirming", 0, "waiting for the payment to confirm"
        return "pending", 0, "checkout opened"
