# Authentication

Dora has one account system: the `users` table in Dora's own database. Email/password and Google/GitHub sign-in
all produce the same session (an HS256 JWT signed with `JWT_SECRET`, `typ: "session"`, sent as
`Authorization: Bearer`). Firebase is used for AI Logic, App Check, Remote Config and Hosting, not for accounts;
adding Firebase Authentication would create a second, disconnected user store, so it is not used.

## The "Type something" bug (root cause)

The sign-in form posted to `/api/auth/register` / `/api/auth/login`. The request models used pydantic length
constraints, so a short password made FastAPI return its default 422 body: a list of pydantic errors such as
`[{"type":"string_too_short","loc":["body","password"],"msg":"String should have at least 8 characters","input":"short",...}]`.
The browser's `api()` helper fell back to `JSON.stringify(detail)` for any non-string detail and showed that text
on screen, including the `input` field, i.e. the password the user had just typed. The browser also said 8
characters while the server required 10, and the unlabeled workspace field was required.

Fix:

- `app/authcore.py` is the single definition of the rules (`PASSWORD_MIN = 10`, `PASSWORD_MAX = 200`, email
  pattern, messages). Request models accept plain strings and the endpoints validate with these helpers, returning
  `{"detail": {"code": ..., "message": ..., "field": ...}}`.
- `app/errors.py` replaces FastAPI's raw validation list everywhere with
  `{"code": "validation_failed", "message": ..., "fields": [...]}` (field names only, never input values), and turns
  unhandled exceptions into a 500 `server_error` with a `request_id` and database outages into 503
  `service_unavailable`. Development logs the traceback. Production logs the request ID and exception class.
- The browser never displays a raw response body. It translates `code` (locale keys `auth.*`, `req.*`) and falls
  back to a generic message by HTTP status. `PW_MIN`/`PW_MAX` in `index.html` match the server (a test checks this).

## Rules and messages

| Situation | HTTP | code | Message |
|---|---|---|---|
| Email and password both empty | 422 | `missing_fields` | Please complete all required fields. |
| Email empty | 422 | `email_required` | Please enter your email address. |
| Email malformed / > 254 chars | 422 | `email_invalid` | Please enter a valid email address. |
| Password empty | 422 | `password_required` | Please enter your password. |
| New password < 10 chars | 422 | `password_too_short` | Your password must contain at least 10 characters. |
| New password > 200 chars | 422 | `password_too_long` | Your password must be 200 characters or fewer. |
| Confirmation missing or empty (sign-up) | 422 | `confirm_required` | Please confirm your password. |
| Confirmation differs | 422 | `password_mismatch` | Your passwords don't match. Please try again. |
| Wrong password or unknown email | 401 | `invalid_credentials` | We couldn't sign you in with those details. Check your email and password, or create an account if you're new to Dora. |
| Email already registered (sign-up) | 409 | `account_exists` | We couldn't create an account with those details. If you already use Dora, sign in instead. |
| Too many attempts | 429 | `rate_limited` | Too many attempts. Please wait a minute and try again. (`Retry-After: 60`) |
| No / invalid token | 401 | `not_authenticated` | Please sign in to continue. |
| Expired token | 401 | `session_expired` | Your session has expired. Please sign in again. |

- Emails are trimmed and lower-cased. The length rules apply to new passwords only, so accounts created under the
  old 8-character rule can still sign in.
- Login returns the same status, code and message for a wrong password and an unknown email, and checks a dummy
  bcrypt hash for unknown emails so response time does not reveal which emails exist.
- Sign-up must say something when the email is taken. Without email verification this can't be fully hidden; the
  message never repeats the address and points to sign-in. Adding email verification would allow a fully neutral
  "check your inbox" response.
- `password_confirm` is required for sign-up (`check_new_password(..., require_confirm=True)`); it is compared with
  `password` and discarded, never stored, logged or echoed in errors. Sign-in does not take a confirmation.
- The workspace name is optional (default: `<name>'s workspace`, max 100 characters).
- On a 401 from any non-auth call the browser drops the token, stores a one-time notice in `sessionStorage` and
  returns to the sign-in screen with "Your session has expired. Please sign in again."

## Show/hide password

Each password field has an eye button (`type="button"`, so it never submits) with `aria-pressed`, `aria-controls`
and a translated `aria-label` ("Show password" / "Hide password"). Passwords are hidden by default, toggling keeps
the typed value, and both fields are hidden again after a successful sign-in.

## Rate limiting

In-process sliding window: `AUTH_RATE_LIMIT_PER_EMAIL` (default 10/min per client address + email) and
`AUTH_RATE_LIMIT_PER_IP` (default 30/min per client address); `0` disables one. Limits are per API process (with N
replicas the effective limit is N times higher) and reset on restart; use a WAF / load-balancer rule for stronger
guarantees. Behind a proxy, run uvicorn with `--proxy-headers --forwarded-allow-ips=...` so the client address is
real. Many users can share one address (offices, schools, carrier NAT); raise the per-address limit if needed.

## Google sign-in (and GitHub)

Server-side OAuth 2.0 authorization-code flow in `app/oauth.py`; the client secret never reaches the browser.

1. `GET {PUBLIC_URL}/api/auth/google/start` creates a signed state (`typ: oauth_state`, provider, nonce, 10-minute
   expiry) and a PKCE S256 verifier, stores `nonce.verifier` in an HttpOnly, SameSite=Lax cookie scoped to
   `/api/auth` (Secure on HTTPS), and redirects to Google with `scope=openid email profile`.
2. `GET {PUBLIC_URL}/api/auth/google/callback` checks the state signature, expiry, provider and that the nonce matches
   the cookie (login-CSRF protection), exchanges the code with the verifier, checks the ID token's audience, issuer
   and expiry, and reads the profile from Google's userinfo endpoint. `email_verified` must be `true`.
3. The account is found by email or created. An existing email/password account with the same verified address is
   linked rather than duplicated (`users.email` is unique) and its password keeps working; the link is audited
   (`login.method_linked`).
4. The browser is sent to `{FRONTEND_URL}/#token=<session>`; the app stores it and clears the fragment at once.
   Failures go to `{FRONTEND_URL}/#auth_error=<code>` with a fixed code, shown as a translated message:
   `oauth_unavailable` (not configured), `oauth_cancelled` (user pressed Cancel), `oauth_state` (expired, reused or
   forged state, or a different browser), `oauth_expired` (code expired/used), `oauth_unverified` (no verified email),
   `oauth_failed` (anything else; details are logged server-side only). The state token cannot be used as a session.

If `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` are not both set, `/api/auth/providers` reports `google: false`, the
button is hidden, `/start` returns `oauth_unavailable`, and email sign-in is unaffected.

### Configuration (Google Cloud Console)

1. APIs & Services > OAuth consent screen: app name, support email, scopes `openid`, `email`, `profile`; while in
   Testing mode add test users.
2. APIs & Services > Credentials > Create credentials > OAuth client ID > Web application.
3. Authorized redirect URI: exactly `{PUBLIC_URL}/api/auth/google/callback` (for local development
   `http://localhost:8000/api/auth/google/callback` with `PUBLIC_URL=http://localhost:8000`).
4. Put the client ID and secret in the backend's environment as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`
   (never in the frontend, never committed). With a Firebase Hosting frontend also set `FRONTEND_URL`
   (see `docs/DEPLOYMENT.md`).

`PUBLIC_URL` is empty in `.env.example` and the production backend address is not in the repository, so the exact
production callback URL must come from your deployment.

### Known risk: account pre-registration

Dora does not verify email addresses for email/password sign-up. Someone could register `victim@example.com` with a
password before the real owner first signs in with Google; the Google sign-in would then link to that account, and
the earlier password would still work. Recommended follow-up: email verification for password sign-ups, or on
first Google link to an unverified password account, reset the password and notify the user.
