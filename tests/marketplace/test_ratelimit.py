"""Attempt limits on sign-in and sign-up: wrong passwords per account, attempts and sign-ups per client address."""
from fastapi.testclient import TestClient

from racksdock_platform.marketplace.services.ratelimit import ACCOUNT_WINDOW_S, LOGIN_WINDOW_S, SIGNUP_WINDOW_S, AttemptLimiter


def _clock(app):
    now = [1000.0]
    app.state.limiter.clock = lambda: now[0]
    return now


def test_limiter_counts_inside_a_sliding_window():
    now = [0.0]
    lim = AttemptLimiter(clock=lambda: now[0])
    for _ in range(3):
        assert lim.wait_s("b", "k", 3, 60) == 0
        lim.add("b", "k", 60)
        now[0] += 10
    assert lim.wait_s("b", "k", 3, 60) == 30  # the oldest of the three (t=0) leaves the window at t=60; now is t=30
    assert lim.wait_s("b", "other", 3, 60) == 0 and lim.wait_s("b", "k", 0, 60) == 0  # per key; 0 = no limit
    now[0] = 60.0
    assert lim.wait_s("b", "k", 3, 60) == 0
    lim.clear("b", "k")
    now[0] = 10_000.0
    lim.add("b", "stale", 60)
    now[0] += 61
    lim.sweep()
    assert lim._hits == {}  # nothing is kept past its window


def test_wrong_passwords_lock_the_account_for_the_window_and_a_correct_sign_in_clears_them(app):
    c, now = TestClient(app), _clock(app)
    assert c.post("/v1/account/signup", json={"email": "u@b.c", "password": "password1"}).status_code == 201
    limit = app.state.settings.login_failures_per_account
    for _ in range(limit - 1):
        assert c.post("/v1/account/login", json={"email": "u@b.c", "password": "nope"}).status_code == 401
    assert c.post("/v1/account/login", json={"email": "u@b.c", "password": "password1"}).status_code == 200  # a correct sign-in clears the count
    for _ in range(limit):
        assert c.post("/auth/login", json={"email": "u@b.c", "password": "nope"}).status_code == 400  # the console route shares the budget
    for route in ("/v1/account/login", "/auth/login"):
        r = c.post(route, json={"email": "u@b.c", "password": "password1"})  # even the right password waits now
        assert r.status_code == 429 and "Too many attempts" in r.json()["detail"] and int(r.headers["retry-after"]) > 0
    assert c.post("/v1/account/login", json={"email": "other@b.c", "password": "x"}).status_code == 401  # another account is not affected
    now[0] += ACCOUNT_WINDOW_S + 1
    assert c.post("/v1/account/login", json={"email": "u@b.c", "password": "password1"}).status_code == 200


def test_an_unknown_email_runs_out_exactly_like_a_real_one(app):
    c, _ = TestClient(app), _clock(app)
    for _ in range(app.state.settings.login_failures_per_account):
        assert c.post("/auth/login", json={"email": "nobody@b.c", "password": "x"}).status_code == 400
    assert c.post("/auth/login", json={"email": "nobody@b.c", "password": "x"}).status_code == 429  # no hint whether the account exists


def test_sign_ups_and_sign_ins_are_limited_per_client_address(app):
    c, now = TestClient(app), _clock(app)
    st = app.state.settings
    st.signup_per_address, st.login_per_address = 3, 4
    assert c.post("/auth/signup", json={"email": "a1@b.c", "password": "password1"}).status_code == 200
    assert c.post("/v1/account/signup", json={"email": "a1@b.c", "password": "password1"}).status_code == 409  # a refused sign-up counts too
    assert c.post("/v1/account/signup", json={"email": "a2@b.c", "password": "password1"}).status_code == 201
    for route in ("/v1/account/signup", "/auth/signup"):
        assert c.post(route, json={"email": "a3@b.c", "password": "password1"}).status_code == 429
    now[0] += SIGNUP_WINDOW_S + 1
    assert c.post("/v1/account/signup", json={"email": "a3@b.c", "password": "password1"}).status_code == 201
    for i in range(4):  # four sign-in attempts from this address, each for a different account
        assert c.post("/v1/account/login", json={"email": f"x{i}@b.c", "password": "x"}).status_code == 401
    assert c.post("/v1/account/login", json={"email": "a2@b.c", "password": "password1"}).status_code == 429
    now[0] += LOGIN_WINDOW_S + 1
    assert c.post("/v1/account/login", json={"email": "a2@b.c", "password": "password1"}).status_code == 200


def test_a_limit_of_zero_is_off(app):
    c, _ = TestClient(app), _clock(app)
    st = app.state.settings
    st.signup_per_address = st.login_per_address = st.login_failures_per_account = 0
    for i in range(15):
        assert c.post("/v1/account/signup", json={"email": f"z{i}@b.c", "password": "password1"}).status_code == 201
        assert c.post("/v1/account/login", json={"email": "z0@b.c", "password": "nope"}).status_code == 401
    assert c.post("/v1/account/login", json={"email": "z0@b.c", "password": "password1"}).status_code == 200
