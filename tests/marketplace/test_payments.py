"""Buying credits: TAO transfers to the treasury (linked wallets, the block watcher), card checkouts at Stripe and NOWPayments
checkouts (webhook + API confirmation), free credits off mainnet, and the admin's view of unmatched transfers."""
import json
import time
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from racksdock_subnet.verifier.config import TrustConfig

from racksdock_platform.marketplace.app import create_app
from racksdock_platform.marketplace.config import Settings
from racksdock_platform.marketplace.models import Deposit, Setting
from racksdock_platform.marketplace.services.payments import nowpayments, stripe
from racksdock_platform.marketplace.services.payments.rates import Rates
from racksdock_platform.marketplace.services.payments.tao import MemoryTao, TaoWatcher, Transfer

sp_core = pytest.importorskip("bittensor.sp_core", reason="TAO payments need the bittensor SDK (pip install 'racksdock-platform[tao]')")
TREASURY = "5FYPgyWUYd5ucaaYYaeFUKtKc7oHanSBXC59mAGQoaM9Rdbv"


@pytest.fixture
def pay_app(tmp_path):
    st = Settings(db_url=f"sqlite:///{tmp_path}/p.db", base_url="http://test", chain_kind="mock", chain_file=tmp_path / "chain.json", platform_key_path=tmp_path / "platform.key", trust=TrustConfig(),
                  tao_treasury=TREASURY, tao_usd=250.0, nowpayments_api_key="np-key", nowpayments_ipn_secret="ipn-secret", free_credits=False, admin_token="adm")
    return create_app(st, background=False)


@pytest.fixture
def client(pay_app):
    return TestClient(pay_app)


def signup(client, email="a@b.c"):
    r = client.post("/v1/account/signup", json={"email": email, "password": "password1"})
    return {"X-API-KEY": r.json()["api_key"]}, r.json()["user_id"]


def link_wallet(client, h, kp, wrap=False, label="main"):
    ch = client.post("/v1/billing/wallets/challenge", headers=h).json()
    msg = ch["message"].encode()
    sig = kp.sign(b"<Bytes>" + msg + b"</Bytes>" if wrap else msg)
    return client.post("/v1/billing/wallets/link", json={"token": ch["token"], "address": kp.ss58_address, "signature": "0x" + sig.hex(), "label": label}, headers=h)


def keypair():
    return sp_core.Keypair.create_from_mnemonic(sp_core.Keypair.generate_mnemonic())


# ---- methods and the free stub -------------------------------------------------------------------------------------------
def test_methods_reflect_the_configuration(client, app):
    m = client.get("/v1/billing/methods").json()
    assert m["tao"] == {"enabled": True, "treasury": TREASURY, "network": "finney", "rate_usd": "250.0"} and m["crypto"]["enabled"] and not m["free"]["enabled"]
    assert m["min_cents"] == 1000
    plain = TestClient(app).get("/v1/billing/methods").json()  # the default test app: no treasury, no processor keys, mock chain => free credits
    assert not plain["tao"]["enabled"] and not plain["crypto"]["enabled"] and plain["free"]["enabled"]


def test_free_credits_only_where_enabled(client, app):
    h, _ = signup(client)
    assert client.post("/v1/billing/credits/purchase", json={"cents": 5000}, headers=h).status_code == 403
    assert client.post("/v1/billing/deposits", json={"method": "free", "cents": 5000}, headers=h).status_code == 403
    c2 = TestClient(app)
    h2, _ = signup(c2)
    d = c2.post("/v1/billing/deposits", json={"method": "free", "cents": 5000}, headers=h2).json()
    assert d["method"] == "free" and d["status"] == "credited" and d["cents"] == 5000
    assert c2.get("/v1/account", headers=h2).json()["credits_cents"] == 5000
    assert c2.get("/v1/billing/usage", headers=h2).json()["events"][0]["kind"] == "purchase"


def test_free_credits_default_is_off_on_mainnet_only():
    assert Settings(chain_kind="mock", chain_network="finney").free_credits_enabled
    assert Settings(chain_kind="subtensor", chain_network="test").free_credits_enabled
    assert not Settings(chain_kind="subtensor", chain_network="finney").free_credits_enabled
    assert Settings(chain_kind="subtensor", chain_network="finney", free_credits=True).free_credits_enabled
    assert not Settings(chain_kind="subtensor", chain_network="test", tao_network="finney").free_credits_enabled  # real TAO is taken: nothing is free


def test_tao_payments_can_be_read_from_another_chain_than_the_subnet(tmp_path):
    assert Settings(chain_network="test").payment_network == "test"
    st = Settings(db_url=f"sqlite:///{tmp_path}/p.db", base_url="http://test", chain_kind="mock", chain_file=tmp_path / "chain.json", platform_key_path=tmp_path / "platform.key", trust=TrustConfig(),
                  chain_network="test", tao_network="finney", tao_treasury=TREASURY, tao_usd=250.0, free_credits=False)
    assert st.payment_network == "finney"
    c = TestClient(create_app(st, background=False))
    assert c.get("/v1/billing/methods").json()["tao"]["network"] == "finney"
    assert c.get("/ui/config").json()["chain_network"] == "test"  # the subnet stays where it is
    h, _ = signup(c)
    assert c.post("/v1/billing/deposits", json={"method": "tao", "cents": 5000}, headers=h).json()["network"] == "finney"


# ---- linking wallets -----------------------------------------------------------------------------------------------------------
def test_link_wallet_with_a_signed_challenge(client):
    h, _ = signup(client)
    kp = keypair()
    r = link_wallet(client, h, kp)
    assert r.status_code == 201 and r.json()["address"] == kp.ss58_address and r.json()["claimed"] == []
    assert client.get("/v1/billing/wallets", headers=h).json()["wallets"][0]["label"] == "main"
    kp2 = keypair()
    assert link_wallet(client, h, kp2, wrap=True).status_code == 201  # a browser wallet's signRaw wraps the bytes
    # the wrong key, a stale token and junk are refused; another account cannot take a linked wallet
    ch = client.post("/v1/billing/wallets/challenge", headers=h).json()
    bad = client.post("/v1/billing/wallets/link", json={"token": ch["token"], "address": kp.ss58_address, "signature": "0x" + keypair().sign(ch["message"].encode()).hex()}, headers=h)
    assert bad.status_code == 400 and "does not match" in bad.json()["detail"]
    assert client.post("/v1/billing/wallets/link", json={"token": "link:x:1.sig", "address": kp.ss58_address, "signature": "00"}, headers=h).status_code == 400
    assert client.post("/v1/billing/wallets/link", json={"token": ch["token"], "address": "not-an-address", "signature": "00" * 64}, headers=h).status_code == 400
    h2, _ = signup(client, "o@b.c")
    assert link_wallet(client, h2, kp).status_code == 409
    assert client.post(f"/v1/billing/wallets/{kp.ss58_address}/unlink", headers=h).json()["unlinked"] == kp.ss58_address
    assert link_wallet(client, h2, kp).status_code == 201


# ---- TAO transfers -----------------------------------------------------------------------------------------------------------
def test_tao_intent_then_transfer_credits_at_the_rate(client, pay_app):
    h, uid = signup(client)
    kp = keypair()
    link_wallet(client, h, kp)
    r = client.post("/v1/billing/deposits", json={"method": "tao", "cents": 50000}, headers=h)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "pending" and d["address"] == TREASURY and d["amount"] == "2.0000" and d["rate"] == "250.0"  # $500 at $250
    assert client.post("/v1/billing/deposits", json={"method": "tao", "cents": 500}, headers=h).status_code == 400  # below the minimum
    tao = pay_app.state.payments.tao
    tao.chain.add_transfer(100, kp.ss58_address, "5SomeoneElse", 10**9)  # not to the treasury
    tao.chain.add_transfer(101, kp.ss58_address, TREASURY, 2_000_000_000)  # 2 τ
    assert tao.scan_once() == 1  # a fresh database starts at the finalized head: block 101
    got = client.get(f"/v1/billing/deposits/{d['id']}", headers=h).json()
    assert got["status"] == "credited" and got["cents"] == 50000 and got["amount"] == "2" and got["external_ref"] == "mock:101:0" and got["from_address"] == kp.ss58_address
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 50000
    ev = client.get("/v1/billing/usage", headers=h).json()["events"][0]
    assert ev["kind"] == "purchase" and ev["cents"] == 50000 and "2 τ at $250.0" in ev["note"]
    assert tao.scan_once() == 0 and client.get("/v1/account", headers=h).json()["credits_cents"] == 50000  # nothing new, nothing double
    # a second transfer without an intent is a deposit of its own, floored to the cent
    tao.chain.add_transfer(102, kp.ss58_address, TREASURY, 123_456_789)
    tao.scan_once()
    deps = client.get("/v1/billing/deposits", headers=h).json()["deposits"]
    second = next(x for x in deps if x["external_ref"] == "mock:102:0")
    assert [x["status"] for x in deps] == ["credited", "credited"] and second["cents"] == 3086 and second["amount"] == "0.123456789"


def test_tao_from_an_unlinked_wallet_waits_and_is_claimed_on_link(client, pay_app):
    h, uid = signup(client)
    kp = keypair()
    tao = pay_app.state.payments.tao
    tao.chain.add_transfer(200, kp.ss58_address, TREASURY, 4 * 10**9)
    tao.scan_once()
    assert client.get("/v1/billing/deposits", headers=h).json()["deposits"] == []
    adm = {"X-Admin-Token": "adm"}
    un = client.get("/v1/admin/deposits?status=unmatched", headers=adm).json()["deposits"]
    assert len(un) == 1 and un[0]["user_id"] is None and un[0]["amount"] == "4"
    r = link_wallet(client, h, kp)
    assert r.json()["claimed"][0]["status"] == "credited" and r.json()["claimed"][0]["cents"] == 100000
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 100000
    # the operator can also assign one by hand
    kp2 = keypair()
    tao.chain.add_transfer(201, kp2.ss58_address, TREASURY, 10**9)
    tao.scan_once()
    dep_id = client.get("/v1/admin/deposits?status=unmatched", headers=adm).json()["deposits"][0]["id"]
    assert client.post(f"/v1/admin/deposits/{dep_id}/assign", json={"user_id": "nope"}, headers=adm).status_code == 404
    assert client.post(f"/v1/admin/deposits/{dep_id}/assign", json={"user_id": uid}, headers=adm).json()["status"] == "credited"
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 125000
    st = client.get("/v1/admin/payments", headers=adm).json()
    assert st["tao_last_block"] == 201 and st["tao"]["enabled"]


def test_a_change_of_network_starts_at_that_chains_head_and_keeps_its_transfers_apart(client, pay_app):
    h, uid = signup(client)
    kp, stranger = keypair(), keypair()
    link_wallet(client, h, kp)
    first = pay_app.state.payments.tao
    first.scan_once()  # the first chain is being read: its bookmark exists
    first.chain.add_transfer(101, kp.ss58_address, TREASURY, 10**9)
    first.chain.add_transfer(102, stranger.ss58_address, TREASURY, 10**9)  # stays unmatched on the first chain
    first.scan_once()
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 25000

    other = MemoryTao()
    other.network = "other"
    other.add_transfer(40, kp.ss58_address, TREASURY, 10**9)  # history on the other chain: before the watcher first read it
    other.add_transfer(101, kp.ss58_address, TREASURY, 2 * 10**9)  # same block and event numbers as the transfer on the first chain
    second = TaoWatcher(first.db, other, TREASURY, first.rates)
    assert second.scan_once() == 1  # from that chain's head, not from the first chain's bookmark
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 75000
    refs = {d["external_ref"] for d in client.get("/v1/billing/deposits", headers=h).json()["deposits"]}
    assert refs == {"mock:101:0", "other:101:0"}
    with first.db.session() as s:
        assert first.last_block(s) == 102 and second.last_block(s) == 101  # one bookmark per chain
        assert second.claim(s, "nobody", stranger.ss58_address) == []  # a transfer waiting on one chain is not claimed while another is read
        assert len(first.claim(s, uid, stranger.ss58_address)) == 1


def test_rows_from_before_the_network_setting_are_adopted_once(client, pay_app):
    h, uid = signup(client)
    kp = keypair()
    link_wallet(client, h, kp)
    tao = pay_app.state.payments.tao
    with tao.db.session() as s:  # what an older release left behind: no network in the reference or in the bookmark
        s.add(Deposit(user_id=uid, method="tao", status="credited", external_ref="77:0", from_address=kp.ss58_address, asset="TAO", amount="1"))
        s.add(Setting(key="tao_last_block", value="77"))
    tao.adopt_legacy("mock")
    tao.adopt_legacy("mock")
    with tao.db.session() as s:
        assert s.get(Setting, "tao_last_block") is None and tao.last_block(s) == 77
        assert tao.record(s, Transfer(77, 0, kp.ss58_address, TREASURY, 10**9)) is None  # the same transfer is not credited twice
    tao.chain.add_transfer(78, kp.ss58_address, TREASURY, 10**9)
    assert tao.scan_once() == 1  # reading goes on from the adopted bookmark
    assert sorted(d["external_ref"] for d in client.get("/v1/billing/deposits", headers=h).json()["deposits"]) == ["mock:77:0", "mock:78:0"]


def test_tao_waits_for_a_price_and_scans_from_now_on_a_fresh_database(client, pay_app):
    h, _ = signup(client)
    kp = keypair()
    link_wallet(client, h, kp)
    tao = pay_app.state.payments.tao
    quotes = {"n": 0}
    tao.rates = Rates(fetch=lambda url: (_ for _ in ()).throw(RuntimeError("down")) if quotes["n"] == 0 else {"bittensor": {"usd": 300}} if "coingecko" in url
                      else {"result": {"TAOUSD": {"c": ["301.5", "1"]}}} if "kraken" in url else {"price": "600"})  # binance is an outlier
    tao.chain.add_transfer(300, kp.ss58_address, TREASURY, 10**9)  # nobody scanned yet and the head moves on: a fresh database starts at the head, so this is history
    tao.chain.add_transfer(301, kp.ss58_address, TREASURY, 10**9)
    assert tao.scan_once() == 1
    d = client.get("/v1/billing/deposits", headers=h).json()["deposits"][0]
    assert d["status"] == "confirming" and d["cents"] == 0  # no price source answered
    quotes["n"] = 1
    tao.scan_once()
    d = client.get("/v1/billing/deposits", headers=h).json()["deposits"][0]
    assert d["status"] == "credited" and d["rate"] == "300.75" and d["cents"] == 30075  # median of the two close quotes; the outlier dropped


def test_cancel_and_expire_tao_intents(client, pay_app):
    h, _ = signup(client)
    d = client.post("/v1/billing/deposits", json={"method": "tao", "cents": 1000}, headers=h).json()
    assert client.post(f"/v1/billing/deposits/{d['id']}/cancel", headers=h).json()["status"] == "expired"
    assert client.post(f"/v1/billing/deposits/{d['id']}/cancel", headers=h).status_code == 409
    d2 = client.post("/v1/billing/deposits", json={"method": "tao", "cents": 1000}, headers=h).json()
    from racksdock_platform.marketplace.models import Deposit
    with pay_app.state.db.session() as s:
        s.get(Deposit, d2["id"]).created_at = "2020-01-01T00:00:00Z"
    assert [x["status"] for x in client.get("/v1/billing/deposits", headers=h).json()["deposits"]] == ["expired", "expired"]
    h2, _ = signup(client, "o@b.c")
    assert client.get(f"/v1/billing/deposits/{d['id']}", headers=h2).status_code == 404


# ---- NOWPayments --------------------------------------------------------------------------------------------------------------
class FakeNow:
    """Stands in for NOWPayments' API: records the invoice, serves the payment record the test sets."""

    def __init__(self):
        self.invoices, self.payments = [], {}

    def __call__(self, method, path, body=None):
        if method == "POST" and path == "/invoice":
            self.invoices.append(body)
            n = len(self.invoices)  # every invoice gets its own id, as at NOWPayments
            return {"id": f"inv-{n}", "invoice_url": f"https://nowpayments.io/payment/?iid=inv-{n}"}
        if method == "GET" and path.startswith("/payment/"):
            return self.payments[path.split("/")[-1]]
        raise AssertionError((method, path))


def ipn(client, body):
    raw = json.dumps(body)
    return client.post("/v1/billing/webhooks/nowpayments", content=raw, headers={"Content-Type": "application/json", nowpayments.SIG_HEADER: nowpayments.sign("ipn-secret", body)})


def test_crypto_checkout_and_webhook(client, pay_app):
    fake = FakeNow()
    pay_app.state.payments.processor._request = fake
    h, _ = signup(client)
    r = client.post("/v1/billing/deposits", json={"method": "crypto", "cents": 10000}, headers=h)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["checkout_url"].startswith("https://nowpayments.io/") and d["status"] == "pending"
    inv = fake.invoices[0]
    assert inv["price_amount"] == "100.00" and inv["order_id"] == d["id"] and inv["ipn_callback_url"] == "http://test/v1/billing/webhooks/nowpayments"
    assert inv["success_url"] == f"http://test/billing?deposit={d['id']}"
    # with the console on its own origin the customer returns there, and the webhook can go through an https proxy of the API
    pay_app.state.settings.ui_url, pay_app.state.settings.nowpayments_ipn_url = "https://console.example.com", "https://console.example.com/v1/billing/webhooks/nowpayments"
    d_console = client.post("/v1/billing/deposits", json={"method": "crypto", "cents": 1500}, headers=h).json()
    inv2 = fake.invoices[1]
    assert inv2["success_url"] == f"https://console.example.com/billing?deposit={d_console['id']}" and inv2["cancel_url"] == "https://console.example.com/billing"
    assert inv2["ipn_callback_url"] == "https://console.example.com/v1/billing/webhooks/nowpayments"
    pay_app.state.settings.ui_url, pay_app.state.settings.nowpayments_ipn_url = "", None
    # a webhook needs a valid signature and a payment the API confirms for this order
    base = {"payment_id": 777, "invoice_id": "inv-1", "payment_status": "waiting", "pay_address": "bc1q...", "price_amount": 100, "price_currency": "usd",
            "pay_amount": 0.0015, "actually_paid": 0, "pay_currency": "btc", "order_id": d["id"], "order_description": "x", "outcome_amount": 98.5, "outcome_currency": "usdt"}
    r = client.post("/v1/billing/webhooks/nowpayments", content=json.dumps(base), headers={"Content-Type": "application/json", nowpayments.SIG_HEADER: "00"})
    assert r.status_code == 400
    assert ipn(client, {**base, "order_id": "dep_missing"}).status_code == 404
    fake.payments["777"] = {**base, "order_id": "dep_other"}
    assert ipn(client, base).status_code == 400  # the API says this payment is someone else's
    fake.payments["777"] = base
    assert ipn(client, base).json()["status"] == "confirming"
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 0
    fake.payments["777"] = {**base, "payment_status": "partially_paid", "actually_paid": 0.0012}
    assert ipn(client, {**base, "payment_status": "partially_paid"}).json()["status"] == "underpaid"
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 8000  # 0.0012 of 0.0015 => 80% of $100
    fake.payments["777"] = {**base, "payment_status": "finished", "actually_paid": 0.0015}
    assert ipn(client, {**base, "payment_status": "finished"}).json()["status"] == "credited"
    assert ipn(client, {**base, "payment_status": "finished"}).json()["status"] == "credited"  # replayed: no double credit
    got = client.get(f"/v1/billing/deposits/{d['id']}", headers=h).json()
    assert got["cents"] == 10000 and got["asset"] == "BTC" and got["amount"] == "0.0015" and got["external_ref"] == "pay:777"
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 10000
    assert [e["cents"] for e in client.get("/v1/billing/usage", headers=h).json()["events"]] == [2000, 8000]
    # an expired checkout never credits, and a processor outage is a clean error
    d2 = client.post("/v1/billing/deposits", json={"method": "crypto", "cents": 2000}, headers=h).json()
    fake.payments["778"] = {**base, "payment_id": 778, "order_id": d2["id"], "payment_status": "expired", "price_amount": 20}
    assert ipn(client, {**base, "payment_id": 778, "order_id": d2["id"], "payment_status": "expired"}).json()["status"] == "expired"
    pay_app.state.payments.processor._request = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("503"))
    assert client.post("/v1/billing/deposits", json={"method": "crypto", "cents": 2000}, headers=h).status_code == 502
    assert len(client.get("/v1/billing/deposits", headers=h).json()["deposits"]) == 3  # d, d_console, d2: the failed checkout left no row


def test_signature_canonical_form_matches_javascript():
    body = {"price_amount": 10.0, "pay_amount": 1e-08, "actually_paid": 0.00012, "order_id": "dep_1", "n": None, "big": 1e21, "s": "a/b é", "ok": True, "list": [1.5, 2.0]}
    assert nowpayments.canonical(body) == '{"actually_paid":0.00012,"big":1e+21,"list":[1.5,2],"n":null,"ok":true,"order_id":"dep_1","pay_amount":1e-8,"price_amount":10,"s":"a/b é"}'
    assert nowpayments.js_number(0.1 + 0.2) == "0.30000000000000004" and nowpayments.js_number(1e-7) == "0.0000001" and nowpayments.js_number(123456789012345680000) == "123456789012345680000"
    np = nowpayments.NowPayments("k", "secret")
    assert np.verify(body, nowpayments.sign("secret", body)) and not np.verify(body, nowpayments.sign("other", body)) and not np.verify(body, None)


def test_outcomes():
    out = nowpayments.NowPayments.outcome
    assert out({"payment_status": "finished", "price_amount": "49.99", "pay_currency": "eth", "actually_paid": "0.0171", "pay_amount": "0.0171"})[:4] == ("credited", 4999, "ETH", "0.0171")
    assert out({"payment_status": "partially_paid", "price_amount": 100, "pay_currency": "usdttrc20", "actually_paid": 25, "pay_amount": 100})[:2] == ("underpaid", 2500)
    assert out({"payment_status": "refunded", "price_amount": 100})[:2] == ("failed", 0) and out({"payment_status": "sending"})[0] == "confirming"
    assert Decimal("1") == 1


def test_challenge_message_is_readable(client):
    h, _ = signup(client)
    ch = client.post("/v1/billing/wallets/challenge", headers=h).json()
    assert ch["message"].startswith("RacksDock: link this wallet to a@b.c (valid until 20") and ch["message"].endswith(" UTC)")


def test_a_crypto_checkout_can_be_cancelled_but_a_payment_that_still_arrives_is_credited(client, pay_app):
    fake = FakeNow()
    pay_app.state.payments.processor._request = fake
    h, _ = signup(client)
    d = client.post("/v1/billing/deposits", json={"method": "crypto", "cents": 2000}, headers=h).json()
    base = {"payment_id": 900, "invoice_id": "inv-1", "payment_status": "waiting", "price_amount": 20, "price_currency": "usd", "pay_amount": 0.01, "actually_paid": 0,
            "pay_currency": "eth", "order_id": d["id"]}
    fake.payments["900"] = base
    assert ipn(client, base).json()["status"] == "confirming"
    r = client.post(f"/v1/billing/deposits/{d['id']}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and "credited" in r.json()["note"]
    assert client.post(f"/v1/billing/deposits/{d['id']}/cancel", headers=h).status_code == 409  # only once
    fake.payments["900"] = {**base, "payment_status": "confirming"}
    assert ipn(client, {**base, "payment_status": "confirming"}).json()["status"] == "cancelled"  # a late progress update does not revive it
    fake.payments["900"] = {**base, "payment_status": "finished", "actually_paid": 0.01}
    assert ipn(client, {**base, "payment_status": "finished"}).json()["status"] == "credited"  # the coins came anyway: credited
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 2000


# ---- Stripe -------------------------------------------------------------------------------------------------------------------
class FakeStripe:
    """Stands in for Stripe's API: records each checkout form, serves the Checkout Session the test sets."""

    def __init__(self):
        self.forms, self.keys, self.pages, self.closed = [], [], {}, []

    def __call__(self, method, path, form=None, idempotency_key=None):
        if method == "POST" and path == "/v1/checkout/sessions":
            self.forms.append(form)
            self.keys.append(idempotency_key)
            sid = f"cs_test_{len(self.forms)}"
            self.pages[sid] = {"id": sid, "object": "checkout.session", "url": f"https://checkout.stripe.com/c/pay/{sid}", "status": "open", "payment_status": "unpaid",
                               "currency": "usd", "amount_subtotal": int(form["line_items[0][price_data][unit_amount]"]), "client_reference_id": form["client_reference_id"]}
            return self.pages[sid]
        if method == "POST" and path.endswith("/expire"):
            sid = path.split("/")[-2]
            if self.pages[sid]["payment_status"] == "paid":
                raise RuntimeError("Stripe answered 400: only open sessions can be expired")
            self.closed.append(sid)
            self.pages[sid]["status"] = "expired"
            return self.pages[sid]
        if method == "GET" and path.startswith("/v1/checkout/sessions/"):
            return self.pages[path.split("/")[-1]]
        raise AssertionError((method, path))


def cards(pay_app, key="sk_live_k"):
    fake = FakeStripe()
    pay_app.state.payments.cards = stripe.Stripe(key, "whsec_s", request=fake)
    return fake


def hook(client, kind, page_id, secret="whsec_s", t=None, claims=None):
    """A webhook event as Stripe posts it; `claims` are extra fields of the object in the body (the platform must not trust them)."""
    raw = json.dumps({"id": "evt_1", "object": "event", "type": kind, "data": {"object": {"id": page_id, "object": "checkout.session", **(claims or {})}}}).encode()
    return client.post("/v1/billing/webhooks/stripe", content=raw, headers={"Content-Type": "application/json", stripe.SIG_HEADER: stripe.sign(secret, raw, int(t or time.time()))})


def test_card_checkout_and_webhook(client, pay_app):
    h, _ = signup(client)
    # without the Stripe keys there is no card method and no webhook
    assert client.get("/v1/billing/methods").json()["card"] == {"enabled": False, "provider": "Stripe"}
    assert client.post("/v1/billing/deposits", json={"method": "card", "cents": 10000}, headers=h).status_code == 403
    assert hook(client, "checkout.session.completed", "cs_test_1").status_code == 404
    fake = cards(pay_app)
    assert client.get("/v1/billing/methods").json()["card"] == {"enabled": True, "provider": "Stripe"}
    r = client.post("/v1/billing/deposits", json={"method": "card", "cents": 10000}, headers=h)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["method"] == "card" and d["status"] == "pending" and d["external_ref"] == "cs_test_1" and d["checkout_url"] == "https://checkout.stripe.com/c/pay/cs_test_1"
    form = fake.forms[0]
    assert form["mode"] == "payment" and form["line_items[0][price_data][unit_amount]"] == "10000" and form["line_items[0][price_data][currency]"] == "usd"
    assert form["client_reference_id"] == d["id"] and form["metadata[deposit_id]"] == d["id"] and fake.keys[0] == d["id"]
    assert form["success_url"] == f"http://test/billing?deposit={d['id']}" and form["cancel_url"] == "http://test/billing" and form["adaptive_pricing[enabled]"] == "false"
    assert 0 < int(form["expires_at"]) - time.time() <= stripe.CHECKOUT_TTL_S
    assert "@" not in json.dumps(form)  # the customer's address is not sent along
    # a webhook needs Stripe's signature, fresh
    assert hook(client, "checkout.session.completed", "cs_test_1", secret="whsec_other").status_code == 400
    assert hook(client, "checkout.session.completed", "cs_test_1", t=time.time() - 3600).status_code == 400
    assert client.post("/v1/billing/webhooks/stripe", content=b"{}", headers={"Content-Type": "application/json"}).status_code == 400
    # events it does not act on are acknowledged, so Stripe does not send them again
    r = hook(client, "payment_intent.succeeded", "pi_1")
    assert r.status_code == 200 and r.json() == {"ok": True, "ignored": "payment_intent.succeeded"}
    # what the body says is not believed: the checkout is read from the API, and that one is not paid
    assert hook(client, "checkout.session.completed", "cs_test_1", claims={"payment_status": "paid", "amount_subtotal": 10000}).json()["status"] == "pending"
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 0
    # a payment method that confirms later: completed but not paid yet, then paid
    fake.pages["cs_test_1"].update(status="complete")
    assert hook(client, "checkout.session.completed", "cs_test_1").json()["status"] == "confirming"
    fake.pages["cs_test_1"].update(payment_status="paid")
    assert hook(client, "checkout.session.async_payment_succeeded", "cs_test_1").json()["status"] == "credited"
    assert hook(client, "checkout.session.completed", "cs_test_1").json()["status"] == "credited"  # sent again: no double credit
    got = client.get(f"/v1/billing/deposits/{d['id']}", headers=h).json()
    assert got["cents"] == 10000 and got["asset"] == "USD" and got["amount"] == "100.00" and got["credited_at"]
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 10000
    ev = client.get("/v1/billing/usage", headers=h).json()["events"]
    assert [e["cents"] for e in ev] == [10000] and ev[0]["note"] == "$100.00 by card via Stripe"
    # a checkout that closes unpaid, and one whose payment fails, never credit
    d2 = client.post("/v1/billing/deposits", json={"method": "card", "cents": 2000}, headers=h).json()
    fake.pages["cs_test_2"].update(status="expired")
    assert hook(client, "checkout.session.expired", "cs_test_2").json()["status"] == "expired"
    d3 = client.post("/v1/billing/deposits", json={"method": "card", "cents": 2000}, headers=h).json()
    fake.pages["cs_test_3"].update(status="complete")
    assert hook(client, "checkout.session.async_payment_failed", "cs_test_3").json()["status"] == "failed"
    # the Stripe account may sell other things: a paid checkout that is not this deposit's own page credits nothing
    fake.pages["cs_test_shop"] = {"id": "cs_test_shop", "status": "complete", "payment_status": "paid", "currency": "usd", "amount_subtotal": 999900, "client_reference_id": None}
    assert hook(client, "checkout.session.completed", "cs_test_shop").json() == {"ok": True, "ignored": "not a checkout of this platform"}
    fake.pages["cs_test_twin"] = {**fake.pages["cs_test_shop"], "id": "cs_test_twin", "client_reference_id": d3["id"]}
    assert hook(client, "checkout.session.completed", "cs_test_twin").json()["ignored"] == "not a checkout of this platform"
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 10000
    by_id = {x["id"]: x["status"] for x in client.get("/v1/billing/deposits", headers=h).json()["deposits"]}
    assert by_id == {d["id"]: "credited", d2["id"]: "expired", d3["id"]: "failed"}
    # Stripe unreachable: the webhook asks to be sent again, and a new checkout is a clean error that leaves no row
    pay_app.state.payments.cards._request = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Stripe answered 503: down"))
    assert hook(client, "checkout.session.completed", "cs_test_1").status_code == 502
    assert client.post("/v1/billing/deposits", json={"method": "card", "cents": 2000}, headers=h).status_code == 502
    assert len(client.get("/v1/billing/deposits", headers=h).json()["deposits"]) == 3


def test_a_card_checkout_can_be_cancelled_and_its_page_is_closed(client, pay_app):
    fake = cards(pay_app)
    h, _ = signup(client)
    d = client.post("/v1/billing/deposits", json={"method": "card", "cents": 2000}, headers=h).json()
    r = client.post(f"/v1/billing/deposits/{d['id']}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and fake.closed == ["cs_test_1"]
    assert hook(client, "checkout.session.expired", "cs_test_1").json()["status"] == "cancelled"  # Stripe's own notice of the closing changes nothing
    # paid in the same moment as the cancel: Stripe refuses to close the page, and the money is credited
    d2 = client.post("/v1/billing/deposits", json={"method": "card", "cents": 3000}, headers=h).json()
    fake.pages["cs_test_2"].update(status="complete", payment_status="paid")
    assert client.post(f"/v1/billing/deposits/{d2['id']}/cancel", headers=h).json()["status"] == "cancelled" and fake.closed == ["cs_test_1"]
    assert hook(client, "checkout.session.completed", "cs_test_2").json()["status"] == "credited"
    assert client.get("/v1/account", headers=h).json()["credits_cents"] == 3000


def test_a_stripe_test_key_is_open_to_the_named_test_accounts_only(client, pay_app):
    """Test cards cost nothing: with a test key nobody gets credits for one except the accounts the operator named."""
    fake = cards(pay_app, key="sk_test_k")
    h, _ = signup(client)
    h2, _ = signup(client, "Tester@Example.com")
    assert client.get("/v1/billing/methods").json()["card"]["enabled"] is False
    assert client.get("/v1/billing/methods", headers=h2).json()["card"]["enabled"] is False
    r = client.post("/v1/billing/deposits", json={"method": "card", "cents": 2000}, headers=h2)
    assert r.status_code == 403 and "not open to this account" in r.json()["detail"] and fake.forms == []
    pay_app.state.settings.stripe_test_emails = ["tester@example.com"]
    assert client.get("/v1/billing/methods", headers=h2).json()["card"]["enabled"] is True
    assert client.get("/v1/billing/methods", headers=h).json()["card"]["enabled"] is False and client.get("/v1/billing/methods").json()["card"]["enabled"] is False
    assert client.post("/v1/billing/deposits", json={"method": "card", "cents": 2000}, headers=h).status_code == 403
    assert client.post("/v1/billing/deposits", json={"method": "card", "cents": 2000}, headers=h2).status_code == 201
    st = client.get("/v1/admin/payments", headers={"X-Admin-Token": "adm"}).json()
    assert st["card_test_mode"] is True and st["card_test_accounts"] == 1
    cards(pay_app, key="rk_live_k")  # a live key (a restricted one here): every account
    assert client.get("/v1/billing/methods").json()["card"]["enabled"] is True
    assert client.get("/v1/admin/payments", headers={"X-Admin-Token": "adm"}).json()["card_test_mode"] is False


def test_stripe_signature_and_outcomes(monkeypatch):
    s = stripe.Stripe("sk_test_k", "whsec_s")
    raw, now = b'{"id":"evt_1"}', 1_800_000_000
    good = stripe.sign("whsec_s", raw, now)
    assert s.verify(raw, good, now) and s.verify(raw, good, now + stripe.TOLERANCE_S) and not s.verify(raw, good, now + stripe.TOLERANCE_S + 1)
    assert not s.verify(raw + b" ", good, now) and not s.verify(raw, stripe.sign("whsec_other", raw, now), now)
    assert not s.verify(raw, None, now) and not s.verify(raw, "v1=abc", now) and not s.verify(raw, "t=abc,v1=abc", now) and not s.verify(raw, "nonsense", now)
    rolled = f"t={now},v1={'0' * 64},{good.split(',')[1]},v0=ignored"  # while a secret is rolled Stripe signs with both
    assert s.verify(raw, rolled, now)
    assert not stripe.Stripe("sk_test_k", "").verify(raw, good, now) and not stripe.Stripe("sk_test_k", "").enabled and not stripe.Stripe("", "whsec_s").enabled
    assert s.test_mode and stripe.Stripe("rk_test_k", "w").test_mode and not stripe.Stripe("sk_live_k", "w").test_mode and not stripe.Stripe("rk_live_k", "w").test_mode
    for bad in ("", "../../v1/balance", "cs_test_1/expire", "pi_123"):
        with pytest.raises(ValueError):
            s.session(bad)
    out = stripe.Stripe.outcome
    paid = {"status": "complete", "payment_status": "paid", "currency": "usd", "amount_subtotal": 4800}
    assert out(paid) == ("credited", 4800, "$48.00 by card via Stripe")
    assert out({**paid, "currency": "brl"})[:2] == ("confirming", 0) and "BRL" in out({**paid, "currency": "brl"})[2]
    assert out({"status": "open", "payment_status": "unpaid"})[0] == "pending" and out({"status": "expired", "payment_status": "unpaid"})[0] == "expired"
    assert out({"status": "complete", "payment_status": "unpaid"})[0] == "confirming"
    assert out({"status": "complete", "payment_status": "unpaid"}, "checkout.session.async_payment_failed")[0] == "failed"
    assert out({"status": "complete", "payment_status": "no_payment_required", "currency": "usd", "amount_subtotal": 4800})[1] == 0  # nothing was paid: nothing is credited
    monkeypatch.setenv("RACKSDOCK_STRIPE_TEST_EMAILS", " Tester@Example.com , second@example.com,")
    monkeypatch.setenv("RACKSDOCK_STRIPE_API_KEY", " sk_test_k\n")
    st = Settings.from_env()
    assert st.stripe_test_emails == ["tester@example.com", "second@example.com"] and st.stripe_api_key == "sk_test_k" and st.stripe_webhook_secret == ""
