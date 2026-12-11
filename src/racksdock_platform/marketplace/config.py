from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from racksdock_subnet.verifier.config import TrustConfig


@dataclass
class Settings:
    db_url: str = "sqlite:///./racksdock-marketplace.db"
    base_url: str = "http://127.0.0.1:8000"
    chain_kind: str = "mock"
    chain_file: Path = Path("./chain.json")
    chain_network: str = "finney"
    netuid: int = 1
    catalog_path: Path | None = None
    catalog_store: Path = Path("/var/lib/racksdock/catalog")  # served at /catalog/<release>/...; /catalog/current is the published release
    default_price_cents: int = 4800  # the fixed hourly price of a server, in cents ($48)
    pending_provider_limit_s: int = 600
    pending_limit_s: int = 600
    host_offline_after_s: int = 90  # dropped socket / stale heartbeats longer than this = outage (3 missed 30 s heartbeats)
    offline_readiness_s: int = 120  # an idle node offline at least this long gets a readiness canary before it is listed again
    probe_timeout_s: float = 3.0
    challenge_timeout_s: float = 60.0
    # no shared defaults: a value published in the source would let anyone call the admin API or forge a session cookie
    admin_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))  # unset = a random token per start: the admin API is closed until RACKSDOCK_ADMIN_TOKEN is set
    secret: str = field(default_factory=lambda: secrets.token_urlsafe(32))  # signs console session cookies; unset = a fresh key per start (sessions end at a restart)
    platform_key_path: Path = Path("/etc/racksdock/platform.key")  # signs the scoring snapshot validators consume (created if missing)
    open_validator_enroll: bool = True
    geoip_db: Path = Path("/var/lib/racksdock/GeoLite2-City.mmdb")  # offline MaxMind database if present
    geoip_http: bool = True  # fall back to ip-api.com (testnet); set 0 on production without the offline database
    validator_enroll_enabled: bool = True  # False: no new validator keys at all (operator-run verifier only); existing keys keep working
    min_validator_stake: float = 0.0
    trust: TrustConfig = field(default_factory=TrustConfig.from_env)
    # payments (services/payments): TAO straight to a treasury coldkey, cards through Stripe, other coins through NOWPayments, free credits off mainnet
    tao_treasury: str = ""  # SS58 coldkey that receives TAO; empty = TAO payments off
    tao_network: str = ""  # chain the TAO payments are read from; empty = the subnet's chain (chain_network). "finney" takes mainnet TAO while the subnet runs on a test network
    tao_usd: float | None = None  # pin the TAO/USD rate (testnet, where test TAO has no price); None = live median of public quotes
    tao_start_block: int | None = None  # first block to scan for transfers on a fresh database; None = from now
    nowpayments_api_key: str = ""
    nowpayments_ipn_secret: str = ""
    nowpayments_sandbox: bool = False
    nowpayments_ipn_url: str | None = None  # where NOWPayments posts payment updates; default {base_url}/v1/billing/webhooks/nowpayments (an https proxy of it works too)
    stripe_api_key: str = ""  # cards through Stripe Checkout (services/payments/stripe); on when this and the webhook secret are set
    stripe_webhook_secret: str = ""  # the signing secret of the Stripe webhook endpoint for {base_url}/v1/billing/webhooks/stripe
    stripe_test_emails: list[str] = field(default_factory=list)  # with a test key, the only accounts that may pay by card (test cards cost nothing)
    free_credits: bool | None = None  # None = on unless this is mainnet (finney) on a real chain
    min_deposit_cents: int = 1000
    # attempt limits on sign-in and sign-up (services/ratelimit); 0 turns one off
    login_per_address: int = 30  # sign-in attempts per client address in 10 minutes
    login_failures_per_account: int = 5  # wrong passwords per account in 15 minutes; a correct sign-in clears them
    signup_per_address: int = 10  # sign-ups per client address in an hour
    ui_url: str = ""  # the console's origin: sign-out and Google sign-in send the browser back there
    cookie_samesite: str = "lax"  # none when console and API are not the same site (forces Secure: https only)
    google_client_id: str = ""  # Continue with Google (services/google_auth); the console shows the button only when both are set
    google_client_secret: str = ""
    google_redirect_uri: str | None = None  # default {base_url}/auth/google/callback
    cors_origins: list[str] = field(default_factory=list)  # console origins allowed to call the API with credentials (a static console on Vercel, a CDN)
    cors_origin_regex: str | None = None  # e.g. https://.*\.vercel\.app for preview deployments
    credit_cutoff_cents: int = 500  # a negative balance alerts at once; at -this every running server of the account is deleted

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ.get
        return cls(
            db_url=e("RACKSDOCK_DB_URL", "sqlite:///./racksdock-marketplace.db"),
            base_url=e("RACKSDOCK_BASE_URL", "http://127.0.0.1:8000"),
            chain_kind=e("RACKSDOCK_CHAIN", "mock"),
            chain_file=Path(e("RACKSDOCK_CHAIN_FILE", "./chain.json")),
            chain_network=e("RACKSDOCK_CHAIN_NETWORK", "finney"),
            netuid=int(e("RACKSDOCK_NETUID", "1")),
            catalog_path=Path(e("RACKSDOCK_CATALOG_MANIFEST")) if e("RACKSDOCK_CATALOG_MANIFEST") else None,
            catalog_store=Path(e("RACKSDOCK_CATALOG_STORE", "/var/lib/racksdock/catalog")),
            default_price_cents=int(e("RACKSDOCK_PRICE_CENTS", "4800")),
            admin_token=e("RACKSDOCK_ADMIN_TOKEN") or secrets.token_urlsafe(32),
            secret=e("RACKSDOCK_SECRET") or secrets.token_urlsafe(32),
            platform_key_path=Path(e("RACKSDOCK_PLATFORM_KEY", "/etc/racksdock/platform.key")),
            open_validator_enroll=e("RACKSDOCK_OPEN_VALIDATOR_ENROLL", "1") == "1",
            validator_enroll_enabled=e("RACKSDOCK_VALIDATOR_ENROLL", "1") == "1",
            geoip_db=Path(e("RACKSDOCK_GEOIP_DB", "/var/lib/racksdock/GeoLite2-City.mmdb")), geoip_http=e("RACKSDOCK_GEOIP_HTTP", "1") == "1",
            min_validator_stake=float(e("RACKSDOCK_MIN_VALIDATOR_STAKE", "0")),
            trust=TrustConfig.from_env(),
            tao_treasury=e("RACKSDOCK_TAO_TREASURY", "").strip(), tao_network=e("RACKSDOCK_TAO_NETWORK", "").strip(),
            tao_usd=float(e("RACKSDOCK_TAO_USD")) if e("RACKSDOCK_TAO_USD") else None,
            tao_start_block=int(e("RACKSDOCK_TAO_START_BLOCK")) if e("RACKSDOCK_TAO_START_BLOCK") else None,
            nowpayments_api_key=e("RACKSDOCK_NOWPAYMENTS_API_KEY", ""), nowpayments_ipn_secret=e("RACKSDOCK_NOWPAYMENTS_IPN_SECRET", ""),
            nowpayments_sandbox=e("RACKSDOCK_NOWPAYMENTS_SANDBOX", "0") == "1", nowpayments_ipn_url=e("RACKSDOCK_NOWPAYMENTS_IPN_URL") or None,
            stripe_api_key=e("RACKSDOCK_STRIPE_API_KEY", "").strip(), stripe_webhook_secret=e("RACKSDOCK_STRIPE_WEBHOOK_SECRET", "").strip(),
            stripe_test_emails=[a.strip().lower() for a in e("RACKSDOCK_STRIPE_TEST_EMAILS", "").split(",") if a.strip()],
            free_credits=None if e("RACKSDOCK_FREE_CREDITS") is None else e("RACKSDOCK_FREE_CREDITS") == "1",
            min_deposit_cents=int(e("RACKSDOCK_MIN_DEPOSIT_CENTS", "1000")),
            login_per_address=int(e("RACKSDOCK_LOGIN_PER_ADDRESS", "30")), login_failures_per_account=int(e("RACKSDOCK_LOGIN_FAILURES_PER_ACCOUNT", "5")),
            signup_per_address=int(e("RACKSDOCK_SIGNUP_PER_ADDRESS", "10")),
            credit_cutoff_cents=int(e("RACKSDOCK_CREDIT_CUTOFF_CENTS", "500")),
            ui_url=e("RACKSDOCK_UI_URL", "").strip().rstrip("/"), cookie_samesite=e("RACKSDOCK_COOKIE_SAMESITE", "lax"),
            google_client_id=e("RACKSDOCK_GOOGLE_CLIENT_ID", ""), google_client_secret=e("RACKSDOCK_GOOGLE_CLIENT_SECRET", ""), google_redirect_uri=e("RACKSDOCK_GOOGLE_REDIRECT_URI") or None,
            cors_origins=[o.strip() for o in e("RACKSDOCK_CORS_ORIGINS", "").split(",") if o.strip()], cors_origin_regex=e("RACKSDOCK_CORS_ORIGIN_REGEX") or None,
        )

    @property
    def payment_network(self) -> str:
        """The chain TAO payments arrive on."""
        return self.tao_network or self.chain_network

    @property
    def free_credits_enabled(self) -> bool:
        """Free, instant credits (the development stub): on by default, except where the subnet or the TAO payments are on mainnet."""
        mainnet = self.chain_kind != "mock" and "finney" in (self.chain_network, self.payment_network)
        return self.free_credits if self.free_credits is not None else not mainnet
