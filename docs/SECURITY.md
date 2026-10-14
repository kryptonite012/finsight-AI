# Security

| Area | Control |
|---|---|
| Passwords | Argon2id (`argon2-cffi`), rehash on parameter change, minimum length + letter + digit |
| Sessions | 15-min JWT access token kept in memory only; opaque refresh token in HttpOnly, SameSite=Strict cookie scoped to `/api/v1/auth`; stored hashed (HMAC-SHA256); rotation with **reuse detection** revoking the token family |
| CSRF | double-submit token (`fs_csrf` cookie + `X-CSRF-Token` header) on refresh/logout; other endpoints use bearer tokens, not cookies |
| Brute force | login rate limits per IP and per email; 5 failures lock the account for 15 minutes |
| Admin bootstrap | `ADMIN_EMAILS` restricts the admin role to listed emails, so on a public URL a stranger cannot claim the first-user admin role |
| Public demo | the shared demo account has the `user` role, cannot change its password and is never locked by failed logins; no admin/support account is seeded in `--public` mode |
| Authorization | server-side ownership checks on every user resource; other users' objects return 404; role checks (`user`, `analyst`, `admin`) for feedback review, model activation, imports, support desk |
| Input validation | Pydantic v2 models with bounds; `extra="forbid"` on preferences; cross-field checks (gate thresholds) |
| SQL injection | SQLAlchemy parameterised queries only |
| XSS | React escaping; strict security headers; API responses carry `Content-Security-Policy: default-src 'none'`; the website (when served by the API) gets a same-origin CSP whose only inline script is allowed by its SHA-256 hash |
| Uploads | 20 MB limit, extension + content-type allow-list, binary detection, CSV parsed as text with row/column limits, stored under a hashed name, path traversal guarded with `resolve_inside` |
| Exports | CSV formula-injection neutralised (`csv_safe`) for every text cell |
| SSRF | `assert_public_http_url` rejects non-http(s) schemes and private/loopback/link-local/metadata targets (used for any user-configurable URL) |
| Secrets | environment variables only; production refuses the default JWT secret, insecure cookies and the embedded worker; log redaction of keys/tokens/passwords; query strings stripped from logged provider URLs |
| CORS | explicit allow-list; credentials only for allowed origins |
| Audit | `audit_logs` with user, IP, request ID and outcome for auth, data, model, portfolio, report and admin actions |
| Jobs | bounded concurrency, timestep limits on training, per-user concurrent-training limit, cooperative cancellation |
| Untrusted content | articles, filings, uploads and provider payloads are treated as data; nothing they contain is executed or followed as instructions |
| Fairness | credibility outputs are presented as model assessments with uncertainty, never as accusations against a person or publisher |

Development-only conveniences (documented, disabled in production): demo admin/support accounts created by the seed script (public mode creates only the low-privilege shared demo account),
password-reset tokens returned in the API response (no SMTP), embedded worker subprocess.

Dependency checks: CI runs `pip-audit`; run `npm audit` for the frontend. Report vulnerabilities privately to the
maintainers rather than opening a public issue.
