# ADR-0033: Username and password login

Date: 2026-12-15
Status: proposed

## Context

The v1.2 Calm UI needs real username and password login while preserving the existing API-token and optional OIDC flows. The self-hosted path must continue to work without paid keys or an external identity provider. Sessions need tenant scope, revocation, password-change handling and browser protection.

## Decision

- **D1 Users.** Store users in a `users` table. Usernames are globally unique, lowercase ASCII matching `[a-z0-9][a-z0-9._-]{2,63}`. The username is the actor id. Display name is free text; each user has one role and a projects array. Tenant scope comes from the user row.
- **D2 Passwords.** Hash with Argon2id through `argon2-cffi` `PasswordHasher` defaults (RFC 9106 low-memory profile); rehash at login when `check_needs_rehash` says so. Passwords must be 12 to 128 characters, must not contain the username (case-insensitive), must not match an entry in the bundled common-password list, and must not consist of one repeated character.
- **D3 Access tokens.** Issue HS256 JWTs that expire after 15 minutes, with claims `sub`, `tid`, `roles`, `projects`, `jti`, `iat`, `exp`, `iss`, `aud` and `sid`. Sign with `RAG_FOUNDRY_JWT_SECRET`, at least 32 bytes. If unset, login is off (503) and the session authenticator is not added to the chain.
- **D4 Request scope and validity.** Load roles and projects from the user row on every request, not from JWT claims. Reject disabled users, revoked session families, and tokens whose `iat` precedes `password_changed_at`.
- **D5 Refresh tokens.** Generate opaque refresh tokens from 32 random bytes and store only their SHA-256 digest. Set cookie `ragf_refresh` with `HttpOnly`, `Secure`, `SameSite=Strict` and `Path=/api/v1/auth`. A stay-signed-in family has an absolute lifetime of 7 days and a `Max-Age`; a session-cookie family has an absolute lifetime of 12 hours and no `Max-Age`.
- **D6 Rotation and reuse.** Rotate the refresh token on every refresh with an atomic mark-used operation. Presenting a used or revoked token again revokes the whole family.
- **D7 CSRF.** Require `X-RAG-Foundry-CSRF: 1` on login, refresh and logout, in addition to `SameSite=Strict`. There is no CORS middleware, so cross-site requests cannot send this header.
- **D8 Login failures.** Return one `login_failed` error for unknown users, wrong passwords and disabled users. Verify a dummy hash for unknown users to keep timing similar. Use a separate `FailedAuthLimiter` instance, keyed by client IP and `user:<username>`.
- **D9 Password and account changes.** Password change, admin reset and disable revoke the user's refresh families. Admin reset sets `must_change_password`; those sessions may call only `me`, `password` and `logout`.
- **D10 Existing authentication.** Keep `ragf_` tokens, OIDC and dev mode unchanged. The authenticator chain order is Token, JwtSession, OIDC.

## Open items

- Multi-tab refresh race: the web client must use single-flight refresh (P11.2).
- The failed-auth limiter is per process.
- Expired refresh-token rows are not purged yet.
- The bundled common-password list is small and self-written.

## Alternatives

- Reuse API tokens for the web: does not provide username and password login or user password management.
- Put refresh tokens in the database in plaintext: a database disclosure would expose active sessions.
- Keep one non-rotating refresh token: reuse would not be detectable.
- Store roles and projects only in JWT claims: changes to a user's access would wait for token expiry.

## Consequences

- Migration 0024 adds users and refresh-token storage and extends auth audit rows.
- The API can issue short-lived access tokens and revoke a session family without changing the existing API-token or OIDC flows.
- Password change, reset and disable invalidate refresh families; access tokens are also checked against current user and family state.
