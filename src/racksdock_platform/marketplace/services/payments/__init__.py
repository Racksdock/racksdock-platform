"""Payments: how credits (USD cents on the account) get bought.

- tao.py          TAO sent straight to the operator's treasury coldkey; a watcher reads finalized blocks and credits transfers
                  from wallets users linked (wallets.py). No hot keys: the treasury only receives.
- stripe.py       cards through Stripe's hosted Checkout; its webhook (re-checked against its API) credits the deposit.
- nowpayments.py  every other coin through NOWPayments' hosted checkout; its webhook (re-checked against its API) credits the deposit.
- ledger.py       the Deposit rows, crediting, and the testnet "free credits" stub.
- rates.py        TAO/USD for converting a transfer into cents.
"""
from __future__ import annotations

import importlib.util
import logging

from .nowpayments import NowPayments
from .rates import Rates
from .stripe import Stripe
from .tao import MemoryTao, SubtensorTao, TaoWatcher
from .wallets import SDK_HINT

log = logging.getLogger("racksdock.payments")


class Payments:
    """Built once per app: the rate feed, the TAO watcher (when a treasury is set), the card checkout and the crypto processor
    (each when its keys are set)."""

    def __init__(self, settings, db):
        self.settings = settings
        self.rates = Rates(fixed=settings.tao_usd)
        self.processor = NowPayments(settings.nowpayments_api_key, settings.nowpayments_ipn_secret, settings.nowpayments_sandbox)
        self.cards = Stripe(settings.stripe_api_key, settings.stripe_webhook_secret)
        if self.cards.enabled and self.cards.test_mode:
            log.warning("card payments run on a Stripe test key: open to %d test account(s) only (RACKSDOCK_STRIPE_TEST_EMAILS)", len(settings.stripe_test_emails))
        self.tao: TaoWatcher | None = None
        if settings.tao_treasury and importlib.util.find_spec("bittensor") is None:
            log.error("RACKSDOCK_TAO_TREASURY is set but TAO payments stay off: %s", SDK_HINT)
        elif settings.tao_treasury:
            mock = settings.chain_kind == "mock"
            chain = MemoryTao() if mock else SubtensorTao(settings.payment_network)
            self.tao = TaoWatcher(db, chain, settings.tao_treasury, self.rates, settings.tao_start_block)
            self.tao.adopt_legacy(chain.network if mock else settings.chain_network)

    def cards_open_to(self, user) -> bool:
        """Cards are for every account with a live key. A test key takes test cards, which cost nothing, so it is for the named
        test accounts only."""
        if not self.cards.enabled:
            return False
        return not self.cards.test_mode or (user is not None and user.email.lower() in self.settings.stripe_test_emails)

    def methods(self, user=None) -> dict:
        """What the billing page offers (to `user`, when the caller is signed in)."""
        st = self.settings
        rate = self.rates.tao_usd() if self.tao else None
        return {"min_cents": st.min_deposit_cents, "credit_cutoff_cents": st.credit_cutoff_cents,
                "tao": {"enabled": self.tao is not None, "treasury": st.tao_treasury, "network": st.payment_network if self.tao else "",
                        "rate_usd": str(rate) if rate is not None else None},
                "card": {"enabled": self.cards_open_to(user), "provider": "Stripe"},
                "crypto": {"enabled": self.processor.enabled, "provider": "NOWPayments"},
                "free": {"enabled": st.free_credits_enabled}}

    def start(self) -> None:
        if self.tao is not None and self.tao.chain.network != "mock":
            self.tao.start()

    def stop(self) -> None:
        if self.tao is not None:
            self.tao.stop()
