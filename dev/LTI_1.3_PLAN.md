# LTI 1.3 Migration Plan

Status: **planning / discussion** — Decisions 1–7 recorded; the three §11 questions need confirmation before implementation begins.
Origin: `TODO.txt` — *"LTI: Migrate to 1.3 — Investigate existing LTI 1.3 libraries / Select one / Migrate."*

---

## 1. Goal

Replace the framework's LMS integration (currently LTI 1.1 via `pylti`) with LTI 1.3
(LTI Advantage), using the **`pylti1p3next`** library. LTI is core framework functionality
(`src/gened/lti.py`), so both applications (`codehelp`, `starburst`) and all components that
participate in deep linking benefit from the migration.

Platform scope: **Canvas (primary) and Moodle are must-support** (both have setup docs today);
Blackboard / D2L / Sakai / Open edX / etc. are best-effort follow-ups, verified against their
quirks (e.g., D2L key rotation, Blackboard shared registrations) when demanded.

Flow scope: **LMS-initiated launches only.** Tool-initiated workflows such as Dynamic Registration
and outbound NRPS/AGS service requests are not part of this migration (Decisions 6–7).

---

## 2. Current state (LTI 1.1)

| Area | Today |
|---|---|
| Library | `pylti` (fork: `pylti@git+https://github.com/liffiton/pylti`), LTI 1.1 only, OAuth 1.0a |
| Launch endpoint | `POST /lti/` — verifies OAuth signature, stashes launch params in Flask session, maps roles (`instructor`/`teachingassistant` → `instructor`, else `student`), requires name or email |
| Identity | User `ext_id = "{consumer}_{lti_user_id}_{email}"` via `ext_login_update_or_create('lti', ...)`; class via `get_or_create_lti_class(lti_consumer_id, context_id, class_name)` |
| Schema | `consumers` (`lti_consumer` key, `lti_secret`, per-consumer `llm_api_key`, `model_id`); `classes_lti` keyed `(lti_consumer_id, lti_context_id)`; `auth_external` keyed `(auth_provider, ext_id)` |
| Consumer management | Admin UI at `/admin/consumer/`; `reload_consumers()` loads all consumers into pylti's in-memory config at startup and after admin changes |
| Deep linking (1.1 style) | `/lti/config.xml` cartridge (Canvas `editor_button`, `ContentItemSelectionRequest`); `/instructor/config/lti_content_select` POSTs `content_items` JSON to `content_item_return_url`; saved links re-launch at `/lti/?dl_table=…&dl_link=…&content_id=…` |
| Auth provider | `'lti'` is an `AuthProviderExt`; users get 0 tokens by default (LLM usage billed to the consumer's `llm_api_key`) |
| Sessions/cookies | `GenEdSessionInterface` (`src/gened/base.py`) sets `SameSite=None` for iframe requests (`Sec-Fetch-Dest: iframe`) and `Lax` otherwise |
| Tests | `tests/test_lti.py` — signs 1.1 launches with `oauthlib` against a `consumer.domain` fixture in `tests/test_data.sql` |
| Docs | Per-app `lti_setup_canvas.md` / `lti_setup_moodle.md` (+ screenshots in `media/docs/`) |

---

## 3. Decision 1 — Phased replacement of 1.1

**Decision: phased replacement.** Implement 1.3 as the primary path and the only path for new
registrations; keep existing 1.1 consumers working during a transition window, then remove 1.1
once institutions have migrated. Do **not** build a permanent dual-stack. (A hard cutover was
rejected because CodeHelp is in production with registered institutions.)

Rationale & migration path:

1. **Data-model conflict with permanent coexistence.** `classes_lti` is keyed
   `(lti_consumer_id, lti_context_id)`, and 1.1/1.3 use different `ext_id` schemes. Launching
   the same course under both a 1.1 and a 1.3 registration would create **two separate classes**
   and **two user accounts** for the same people.
2. **Legacy & maintenance burden.** 1.1 relies on OAuth 1.0a shared secrets and is superseded by
   1.3 across all major LMSes. Maintaining two launch flows, registration models, deep-linking
   mechanisms, and test suites is unsustainable for a single-maintainer project.
3. **Transition behavior.** Existing 1.1 classes and users are left in place; institutions
   adopting 1.3 register fresh, and no data is merged or re-pointed. A few users may temporarily
   have two accounts during the transition, which is acceptable since LTI links in any course
   still route them to the right resources.

End state: **one registration model (1.3)**; `pylti`, `/lti/config.xml`, and all 1.1 code paths
removed.

---

## 4. Decision 2 — Library: `pylti1p3next`

**Chosen: [`pymsglobal/pylti1p3next`](https://github.com/pymsglobal/pylti1p3next)** (per maintainer
direction, 2026-12).

| Fact | Detail |
|---|---|
| What it is | Multi-maintainer fork of `dmitry-viskov/pylti1.3` (via `christianp/pylti1p3next`), under `pymsglobal` |
| Maintainability | Multiple maintainers (Sébastien Philippot, Christian Lawson-Perfect, Nikolas Nyby); active (`v2.0.2`, 2026-06; `pyjwt` 2.x support) |
| License | MIT (compatible with AGPL) |
| Packaging | PyPI package **`pylti1p3next`**; import name remains **`pylti1p3`** |
| Flask support | `pylti1p3.contrib.flask`: `FlaskRequest`, `FlaskOIDCLogin`, `FlaskMessageLaunch`, `FlaskSessionService`, `FlaskCookieService`, `FlaskServiceConnector` |
| Config | Supports a custom **`ToolConfAbstract`** implementation (needed for DB-backed registrations) and "one issuer ~ many client-ids" (needed for Canvas) |
| Typing | No type stubs — will need `# type: ignore[import-untyped]` or a local stub under `mypy` strict |

Alternatives not chosen:

- **Hand-build on Authlib + `joserfc`**: avoids a new dependency, but requires hand-rolling the
  security-critical OIDC launch flow, JWT validation, nonce/state handling, and deep-link JWT
  signing. Kept as fallback only.
- **Other libraries** (`dmitry-viskov/pylti1.3`, `simplelti`, etc.): superseded by this fork,
  immature, or 1.1-only.

**Integration work we still own:**

1. **Registration storage** — implement a SQLite-backed `ToolConfAbstract` (picks up admin
   edits without a restart, unlike `reload_consumers()`) over the new `lti_registrations`
   table (Decision 3).
2. **Key management** — one global RSA keypair per app, DB-stored, with a public JWKS endpoint
   (Decision 4).
3. **Per-platform quirks** — e.g., Canvas ("one issuer ~ many client-ids"), Blackboard shared
   registrations, D2L key rotation (§14).
4. **Ops** — unaudited dependency; pin `pylti1p3next~=2.0`, watch upstream, and be prepared to
   fork if needed.

*Note on state storage:* Nonce/state/launch-data storage uses the library's default
session-based `FlaskSessionService`, validated against the user's session cookie—no separate
server-side DB table is needed.

---

## 5. Decision 3 — Registration schema: new `lti_registrations` table

**Decision: add a new `lti_registrations` table** for 1.3 registrations, rather than extending
`consumers` with a version column.

- The new table holds the 1.3 registration fields (issuer, `client_id`, auth endpoints,
  `key_set_url`, `deployment_ids`) plus per-registration `llm_api_key` /
  `model_id`; `UNIQUE(issuer, client_id)` covers Canvas' "one issuer ~ many client-ids".
- `classes_lti` gains a nullable `lti_registration_id` (exactly one of the consumer/registration
  FKs set). Existing 1.1 rows continue to use the consumer FK; supporting 1.3 registrations
  requires updating class lookup, admin queries, and the `llm.py` billing join to handle the
  registration FK as well.
- `consumers` is left as-is for 1.1 and dropped when 1.1 is removed (Phase 7).

Rationale: 1.3 registration data doesn't map onto `consumers`' 1.1-shaped columns (there is no
consumer key; `lti_consumer` is `UNIQUE`, which conflicts with multi-client-id issuers), and
repurposing the table would overload column semantics and require a cleanup migration at
Phase 7 anyway. The new-table option costs a handful of mechanical downstream touch points but
is clean throughout the transition and at the end state. The admin UI shows 1.1 consumers and
1.3 registrations as separate lists during the transition.

---

## 6. Decision 4 — Key management: one global tool keypair per app

**Decision: one global RSA keypair per app** (codehelp and starburst each get their own, since
each app has its own database), rather than per-registration keypairs.

- **Threat model (rationale):** the private key signs *our outgoing* JWTs (deep-link responses,
  future NRPS/AGS requests) — never launch verification, which uses the platform's keys. Key
  compromise therefore means impersonating the tool to the LMSes (content injection now; roster
  PII if NRPS lands), not impersonating users. That bounds the risk enough that per-registration
  isolation isn't needed now; the JWKS can carry additional keys later without a schema change.
- **Storage:** DB table (`kid`, PEM private key, public key, created), generated by a `flask`
  CLI command. Unencrypted for now — same exposure class as the `lti_secret` and `llm_api_key`
  values already stored there. **TODO:** encrypt sensitive columns (this key included) as part
  of future work on sensitive data at rest.
- **Protection:** the private key is never rendered in the admin UI after creation (admin sees
  the `kid`, public key, and JWKS URL only).
- **JWKS endpoint:** `/lti/jwks.json`. Publish a new public key before using it for signing;
  retain retired public keys only while valid signed tokens may depend on them, then remove
  them. Remove a compromised key promptly; platform JWKS caches may delay effective revocation.

---

## 7. Decision 5 — User identity scheme: `ext_id = "{registration_id}_{sub}"`

**Decision: 1.3 users are identified by `ext_id = "{registration_id}_{sub}"`** (2026-12), where
`registration_id` is the `lti_registrations` row ID (Decision 3) and `sub` is the ID-token subject
claim. The launch is **rejected if `sub` is absent**. Email is *not* part of the key (unlike 1.1's
`{consumer}_{lti_user_id}_{email}`); `users.email` is still stored and updated on every launch via
`ext_login_update_or_create`'s update path.

Rationale & platform research (for the must-support LMSes, §1):

1. **Spec guarantees are registration-scoped.** `sub` is only guaranteed stable and unique *within*
   a registration (`iss` + `client_id`); OIDC permits platforms to return different `sub` values for
   the same user under different `client_id`s. Any scheme relying on cross-registration stability of
   `sub` relies on unspecified behavior.
2. **Canvas shares one issuer across institutions.** All Instructure-hosted instances use
   `https://canvas.instructure.com` as the issuer regardless of institution domain (Instructure
   launch-overview docs; [canvas-lms#1935](https://github.com/instructure/canvas-lms/issues/1935)),
   and `sub` is an opaque UUIDv4 always included regardless of the key's `privacy_level`. A
   `{iss}_{sub}` scheme would therefore rest on Canvas UUIDs never colliding *across institutions*;
   if that ever broke (e.g., self-hosted Canvas with non-UUID subs), two different humans would
   silently share one account — a PII leak.
3. **Moodle obfuscates `sub` per tool.** Moodle's issuer is per-site, but its `sub` is an obfuscated
   value generated per tool registration (pairwise-ish), so `{iss}_{sub}` would not deliver account
   continuity across registrations there anyway.
4. **Rejected alternative `{iss}_{sub}`:** its one advantage — same-issuer re-registration continuity
   — is only half a benefit regardless (classes stay keyed on `registration_id` per Decision 3, so
   re-created registrations orphan class data even when accounts survive), and it carries the
   collision risk above.
5. **Cost accepted:** deleting + re-creating a registration orphans user accounts and classes —
   already covered by Decision 1 (fresh registrations ⇒ fresh accounts is acceptable). Mitigations:
   the admin deletion guard (block deleting a registration referenced by `classes_lti`) plus
   admin/docs guidance to *edit registrations in place rather than delete-and-recreate*.
6. **Dropping email from the key** also fixes a 1.1 quirk (accounts orphaned when a user's email
   changed) and matches 1.3 reality, where email claims are often absent (Canvas `privacy_level`,
   Moodle).

---

## 8. Decision 6 — LTI Advantage services: deep linking only for now

**Decision: implement deep linking as the only LTI Advantage service** (2026-12). NRPS (roster
sync) and a data-privacy launch flow are deferred until demand exists; AGS (grade passback),
submission review, and course groups are out of scope. The launch handler should tolerate optional
service claims and keep them available in validated launch data, but must not treat their URLs as
registration-wide settings: service endpoints may be launch/context-specific and can vary between
messages. No service-specific database columns are needed now; if a future service needs durable
or asynchronous access, decide then what launch/context data to persist.

Rationale:

1. **Deep linking is unambiguously must-have.** It directly replaces the 1.1
   `ContentItemSelectionRequest` flow that components (`tutors`, `learning_contexts`) already build
   `ConfigShareLink` URLs around; without it the migration is a functional regression.
2. **NRPS is the most expensive service to add** (service-endpoint discovery, scoped OAuth tokens,
   roster storage, periodic re-sync for mid-semester enrollments/drops) and nothing in the current
   1.1 feature set needs it — launches provision users on demand today. NRPS `user_id` values are
   also per-registration, so adding NRPS later doesn't change the identity scheme (Decision 5).
3. **The data-privacy flow can reuse existing deletion logic.**
   `data_deletion.py::delete_user_data()` is already fully implemented and component-aware. If a
   supported, standardized privacy-launch flow is later selected, its message validation and
   response must follow that specification; do not assume it is an NRPS/AGS-style service URL
   supplied in an ordinary LTI launch.
4. **Keeping optional service claims available in validated launch data is low-cost** and avoids
   conflating launch-scoped service details with registration configuration. Durable storage can be
   designed if and when a future service requires it.

---

## 9. Decision 7 — Manual registration only

**Decision: support manual registration only** — an admin configures the integration on both
sides: entering LMS-issued registration details in the tool's admin UI and copying tool-side
configuration values into the LMS, matching today's manually managed consumer flow (2026-12).
Dynamic Registration is not implemented; if demand appears, it can be added later as an additive
registration endpoint writing to the same `lti_registrations` table.

Rationale:

1. **Dynamic Registration is real work with no current counterpart**: hosting a registration
   endpoint, validating registration tokens, persisting platform-pushed configuration, and handling
   re-registration/updates.
2. **Manual fits the existing flow and the in-place editing model.** The current admin flow already
   matches what institutions are used to, and Decisions 3/5 lean toward *editing* registrations in
   place rather than re-creating them.
3. **The main benefit — bulk onboarding across many Canvas subaccounts — is not a stated need**
   (§1 lists a small set of institutions with existing setup docs).
4. **Admin-UI consequence:** the admin UI is where the "what do I copy into Canvas/Moodle"
   instructions live; per-LMS setup instructions are UI-phase work (Phase 4), not an
   architectural concern.

---

## 10. LTI 1.1 → 1.3 differences affecting this codebase

`pylti1p3next` handles the OIDC third-party-initiated login flow and ID-token JWT verification.
The protocol differences that directly affect this codebase are:

- **Deep linking**: 1.1 `ContentItemSelectionRequest` (form POST of `content_items` JSON) becomes
  `LtiDeepLinkingRequest` (`message_launch.is_deep_link_launch()`), returning a **signed JWT**
  with a `content_items` claim to `deep_link_return_url`. The content-item format
  (`@context`/`@graph`) is unchanged, so `_lti_select_options()` and `lti_content_select.html`
  are largely reusable.
- **Saved deep links**: item `url`s (`/lti/?dl_table=…&dl_link=…&content_id=…`) become the
  `target_link_uri` of future 1.3 launches; `_resolve_deep_link()` logic is reusable inside the
  new launch flow.
- **Roles**: 1.3 roles are URIs (`http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor`,
  `#Learner`, `#TeachingAssistant`, …) rather than short strings.
- **Identity**: 1.3 user ID is the `sub` claim (per-`client_id` on some LMSes); users are keyed by
  `ext_id = "{registration_id}_{sub}"` (Decision 5).
- **Registration data**: replaces `(lti_consumer, lti_secret)` with issuer, `client_id`,
  `auth_login_url`, `auth_token_url`, (`auth_audience`), `key_set_url`, `deployment_id`(s), and
  tool public key/JWKS. No `config.xml` cartridge in 1.3.

---

## 11. Open questions

1. **New-window vs. iframe launches?**
   `GenEdSessionInterface` already handles `SameSite=None` for iframes (§2), so decide the
   desired 1.3 launch UX and verify iframe behavior during implementation.
2. **Saved deep-link parameter scheme:** keep the existing `dl_table`/`dl_link`/`content_id`
   query-param scheme for saved-link re-launches, or introduce a new custom-param scheme?
   Affects `_resolve_deep_link()` and components' `ConfigShareLink` URLs.
3. **Role mapping:** 1.3 role URIs → `instructor`/`student`; confirm TA/designer/observer
   handling (today: TA → `instructor`, everything else → `student`).

---

## 12. Implementation outline

Phases are indicative; ordering within a phase is flexible. Each phase should keep the test suite
green (§13).

### Phase 1 — Foundations

1. **Schema migration** (`src/gened/migrations/`): new registration storage per Decision 3,
   with no service-specific columns required for the initial scope (Decision 6).
2. **Key tooling**: `flask` CLI command to generate an RSA keypair; storage and
   protection per Decision 4.
3. **DB-backed `ToolConfAbstract`**: map registrations → library config (including "one issuer ~
   many client-ids" for Canvas).
4. **JWKS endpoint**: expose the tool's public key(s) at `/lti/jwks.json` (Decision 4).
5. Add `pylti1p3next~=2.0` to `pyproject.toml`.

### Phase 2 — Launch endpoints & provisioning

6. **OIDC login-initiation endpoint** (e.g., `GET|POST /lti/login`): validate params,
   `FlaskOIDCLogin.redirect(target_link_uri)`; keep parity with `lti_error` handling.
7. **Launch callback endpoint** (e.g., `POST /lti/launch`): `FlaskMessageLaunch` validation,
    port `_validate_launch()` checks (required claims, name/email) onto 1.3 claims, and map roles
    from role URIs (Q3); tolerate optional service claims and keep them available in validated
    launch data without treating their endpoints as registration-wide values (Decision 6).
8. **Provisioning**: `ext_id = "{registration_id}_{sub}"`, `sub` required, email dropped from
   the key (Decision 5); `get_or_create_lti_class` keyed on the new registration; preserve
   `query_tokens=0` default and per-registration `llm_api_key`/`model_id`.

### Phase 3 — Deep linking

9. **Deep-link launch detection** (`is_deep_link_launch()`) on the launch endpoint; instructor-only
   gate as today.
10. **Content-select page rework**: reuse `_lti_select_options()` / `lti_content_select.html`
    content-item construction, submitting via a **signed JWT** to `deep_link_return_url`.
11. **Saved deep-link launches**: resolve saved-link params (Q2) inside the 1.3 launch flow via
    `_resolve_deep_link()`, preserving fallback-flash behavior on unresolvable links.
12. Verify components' `ConfigShareLink.render_url(...)` URLs work as 1.3 `target_link_uri`
    values (absolute URLs, query args preserved through the LMS round-trip).

### Phase 4 — Admin UI

13. **Registration form** (`src/gened/admin/consumers.py` + templates): new registration fields,
    key generation/JWKS URL display, deletion guards (`classes_lti` check) and "edit in place,
    don't delete-and-recreate" guidance (Decision 5), and per-LMS setup instructions (Decision 7).
14. Replace/augment `reload_consumers()` with the DB-backed `ToolConf`.

### Phase 5 — Tests

15. **Test platform harness**: generate ID-token JWTs signed with a test RSA keypair, simulate the
    OIDC redirect → `form_post` callback, and cover:
    - 1.3 auth failures (unknown issuer/client_id, bad signature, expired token, nonce replay,
      state mismatch),
    - existing 1.1 coverage ported to 1.3 (roles, class provisioning/name updates, multi-user
      isolation, content select, deep links + fallbacks/access denial).
16. **Test data**: add 1.3 registration fixture + test keys in `tests/test_data.sql`. Keep 1.1
    tests green until Phase 7.

### Phase 6 — Docs

17. Rewrite `lti_setup_canvas.md` and `lti_setup_moodle.md` for 1.3 registration flows (with
    updated screenshots in `media/docs/`).
18. Update admin-facing guidance and any privacy/DPIA docs that mention LTI data handling.

### Phase 7 — Migration & 1.1 removal

19. **Transition**: run 1.1 + 1.3 in parallel, document institution re-registration steps, and
    announce deprecation date.
20. **Remove 1.1**: delete `pylti` usage + dependency, `config.xml` template/route, 1.1 launch
    code, unused `oauthlib` test usage, and obsolete 1.1 tests.

---

## 13. Verification

- Standard test/lint suite (`pytest`, `mypy`, `ruff check --fix`, `djlint src`).
- Manual integration test against the **IMS reference tool** (`lti-ri.imsglobal.org`) and a
  **Canvas sandbox** course before institutional rollout.
- Confirm end-to-end: launch → login → provisioned user/class → content-select deep link →
  saved-link re-launch → fallback behavior on bad links, plus nonce replay rejection.

## 14. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Library stalls / vulnerabilities | Pin `pylti1p3next~=2.0`; multi-maintainer org reduces risk; fork if needed (§4) |
| Platform key rotation (D2L ~hourly) | Use a short cache lifetime for platform JWKS; verify caching behavior if D2L support is implemented (best-effort, §1) |
| Per-platform quirks in the wild | "One issuer ~ many client-ids" config model; manual integration testing per LMS |
