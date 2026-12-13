# 0016 — Browser token-entry flow for the settings UI

- **Date:** 2026-12-14
- **Status:** Accepted
- **Amends:** [0014](0014-settings-ui-encrypted-credentials.md) (auth mechanism for browser use; gate, encryption, and off-switch unchanged)

## Context

ADR 0014 required the API bearer token on every settings route, with
no login form. A plain browser sends no `Authorization` header, so
opening the settings page over Tailscale Serve returned a JSON `401`
"unauthorized" with no way in — a real UX gap, not user error. The
operator needs to enter credentials from a phone browser.

## Decision

- `GET /settings` with no credentials presented and an HTML `Accept`
  header renders a token-entry form (same dead-simple page shell,
  one password field, no JS, no external resources) instead of a
  JSON 401. API clients (`Accept: application/json`, or any
  `Authorization` header present-but-wrong) keep the JSON 401.
- `POST /settings/auth` accepts the token from a form body (or a
  JSON body), verifies it with a constant-time comparison, never
  logs it, and on success sets a session cookie and redirects (303)
  to `/settings`. On failure it re-renders the form with a generic
  "not accepted" message and sets no cookie.
- Cookie: name `solix2nut_settings`, value is the token itself,
  `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, session-only (no
  expiry). It is accepted ONLY on the settings routes (`/settings`,
  `/settings/status`, `/settings/disable`, `/restart`); the read
  API and MCP routes take Bearer only. Consequence, stated
  plainly: the cookie only works over HTTPS (Serve), so plain-`http`
  LAN access keeps showing the token form.
- No `?token=` support, ever: URLs get logged. No HTTP Basic auth:
  it would widen the API auth surface and browsers cache Basic
  credentials per-origin beyond the settings routes.
- The restart form on the settings page works via the cookie
  session; `POST /restart` returns an HTML "Restarting" page for
  form submissions and JSON for API clients.

## Alternatives considered

- Query-param token (`?token=`): rejected — URLs are logged by
  proxies, servers, and history.
- HTTP Basic auth for the page: rejected — per-origin credential
  caching and a second auth mechanism on the API.
- Requiring a header-setting browser extension: rejected — the
  operator works from a phone.

## Consequences

- Browser sign-in is one extra step (enter the token once per
  browser session); the gate, encryption, warning banner, and
  off-switch are unchanged.
- The settings routes are still the only HTML in the app; MCP
  exposes none of this.
