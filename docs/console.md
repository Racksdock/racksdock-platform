# The console

How the web console and this API work together. Settings are environment variables of `racksdock-marketplace`.

The console is a static site on its own origin; this platform is its API and its server side
(`routers/session.py`, `services/session.py`, `services/google_auth.py`): `/ui/config`, `/auth/login`, `/auth/signup`,
`/auth/google`, `/logout`, and the session cookie the API accepts next to API keys. Settings:

```
RACKSDOCK_SECRET=<random, 32+ chars>              # signs the session cookie; unset = a fresh key per start, so every restart signs everyone out
RACKSDOCK_ADMIN_TOKEN=<random, 32+ chars>         # the X-Admin-Token of /v1/admin; unset = a random token per start, so the admin API is closed
RACKSDOCK_LOGIN_PER_ADDRESS=30                    # sign-in attempts per client address in 10 minutes (0 = no limit)
RACKSDOCK_LOGIN_FAILURES_PER_ACCOUNT=5            # wrong passwords per account in 15 minutes; then 429 until the window passes
RACKSDOCK_SIGNUP_PER_ADDRESS=10                   # sign-ups per client address in an hour
RACKSDOCK_UI_URL=https://console.example.com      # the console's origin: sign-out and Google sign-in send the browser back there
RACKSDOCK_COOKIE_SAMESITE=none                    # only when console and API are not the same site (forces Secure: https only)
RACKSDOCK_CORS_ORIGINS=https://console.example.com   # when the console calls this origin directly (VITE_API_URL) rather than through a proxy
RACKSDOCK_CORS_ORIGIN_REGEX=https://.*\.vercel\.app  # optional, preview deployments
RACKSDOCK_GOOGLE_CLIENT_ID=... RACKSDOCK_GOOGLE_CLIENT_SECRET=...   # Continue with Google; RACKSDOCK_GOOGLE_REDIRECT_URI optional
```

Nothing but the API is served here: `/` and the console's paths are 404.
Serve the API over https before pointing a console at it directly: browsers block http calls from an https page.
