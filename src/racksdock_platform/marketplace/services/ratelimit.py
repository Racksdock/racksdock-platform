"""Attempt limits on sign-in and sign-up, so a password cannot be guessed at speed and addresses cannot be tried in bulk.

Three budgets, each a count inside a sliding window (Settings: 0 turns one off):
  - sign-in attempts per client address        login_per_address in 10 minutes
  - wrong passwords per account                login_failures_per_account in 15 minutes; a correct sign-in clears them
  - sign-ups per client address                signup_per_address in an hour
The account budget is keyed by the email that was typed, whether or not an account has it: an unknown address runs out
exactly like a real one, so the limit does not tell the two apart. Counters live in memory: one process serves the API.

The client address is request.client.host. Behind a reverse proxy on this machine uvicorn already replaces it with the
address the proxy saw (X-Forwarded-For from 127.0.0.1 only), so a header sent by the client itself is never believed."""
from __future__ import annotations

import math
import time
from collections import deque

from fastapi import HTTPException, Request

LOGIN_WINDOW_S, ACCOUNT_WINDOW_S, SIGNUP_WINDOW_S = 600.0, 900.0, 3600.0
_SWEEP_EVERY = 500  # operations between sweeps of expired counters


class AttemptLimiter:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._windows: dict[str, float] = {}
        self._ops = 0

    def _live(self, bucket: str, key: str, per_s: float) -> deque[float]:
        self._windows[bucket] = per_s
        self._ops += 1
        if self._ops % _SWEEP_EVERY == 0:
            self.sweep()
        q = self._hits.get((bucket, key))
        if q is None:
            return deque()
        cutoff = self.clock() - per_s
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            del self._hits[(bucket, key)]
        return q

    def wait_s(self, bucket: str, key: str, limit: int, per_s: float) -> float:
        """Seconds until one more attempt fits; 0 when it fits now."""
        if limit <= 0:
            return 0.0
        q = self._live(bucket, key, per_s)
        return 0.0 if len(q) < limit else max(0.0, q[len(q) - limit] + per_s - self.clock())

    def add(self, bucket: str, key: str, per_s: float) -> None:
        self._windows[bucket] = per_s
        self._hits.setdefault((bucket, key), deque()).append(self.clock())

    def clear(self, bucket: str, key: str) -> None:
        self._hits.pop((bucket, key), None)

    def sweep(self) -> None:
        now = self.clock()
        for k in [k for k, q in self._hits.items() if not q or q[-1] <= now - self._windows.get(k[0], SIGNUP_WINDOW_S)]:
            del self._hits[k]


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _account(email: str) -> str:
    return email.strip().lower()[:320]


def _refuse(wait: float) -> None:
    minutes = max(1, math.ceil(wait / 60))
    raise HTTPException(429, f"Too many attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.", headers={"Retry-After": str(max(1, math.ceil(wait)))})


def _spend(request: Request, bucket: str, key: str, limit: int, per_s: float) -> None:
    lim: AttemptLimiter = request.app.state.limiter
    wait = lim.wait_s(bucket, key, limit, per_s)
    if wait > 0:
        _refuse(wait)
    if limit > 0:
        lim.add(bucket, key, per_s)


def before_login(request: Request, email: str) -> None:
    """Before the password is looked at: 429 when this client or this account has used up its attempts."""
    st = request.app.state.settings
    wait = request.app.state.limiter.wait_s("account", _account(email), st.login_failures_per_account, ACCOUNT_WINDOW_S)
    if wait > 0:
        _refuse(wait)
    _spend(request, "login", client_address(request), st.login_per_address, LOGIN_WINDOW_S)


def login_failed(request: Request, email: str) -> None:
    if request.app.state.settings.login_failures_per_account > 0:
        request.app.state.limiter.add("account", _account(email), ACCOUNT_WINDOW_S)


def login_succeeded(request: Request, email: str) -> None:
    request.app.state.limiter.clear("account", _account(email))


def before_signup(request: Request) -> None:
    _spend(request, "signup", client_address(request), request.app.state.settings.signup_per_address, SIGNUP_WINDOW_S)
