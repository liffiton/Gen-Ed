# LTI 1.3 Migration Plan

Status: **ready for the Canvas trial (Phase 1) and Phase 2, which can run in parallel.** Items marked
**[verify]** are assumptions that the trial must confirm before Phase 3 starts and before the Phase 2
migration is run in production.

---

## 1. Goal and scope

Add LTI 1.3 to the framework (`src/gened/`, so both CodeHelp and Starburst benefit) using
`pylti1p3next`, then retire LTI 1.1 (`pylti`) once it is no longer in use.

- **Platforms:** Canvas (primary; nearly all current users) and Moodle must work. Others are
  best-effort, if demanded.
- **In scope:** LMS-initiated launches, deep linking (picking content to link from the LMS), and setup
  by Dynamic Registration.
- **Out of scope:** roster sync (NRPS), grade passback (AGS), data-privacy launches, and Platform
  Storage. Launches must tolerate the related claims and ignore them.

### Rollout policy

- New registrations use 1.3. Existing classes stay on 1.1 as far as the LMS allows, and we do no
  bulk data migration.
- Schools keep their 1.1 tool installed, alongside 1.3, until its courses finish.
- **Mixed courses are expected.** When a 1.3 tool is installed on the same domain as a 1.1 tool,
  Canvas starts launching matching 1.1 module items and assignments through 1.3, with no opt-out,
  while the 1.1 course menu link keeps launching 1.1. An account-level install affects every course
  below it. Decisions 2 and 3 make both kinds of launch reach the same class and user.

---

## 2. Decisions

### Decision 1: Library is `pylti1p3next`

[`pymsglobal/pylti1p3next`](https://github.com/pymsglobal/pylti1p3next), pinned `~=2.0`; it is
imported as `pylti1p3`.

- It handles the security-critical parts (OIDC login, token validation, deep-link signing), is
  MIT-licensed, has several maintainers, and includes Flask support.
- Fallback if it proves unsuitable: build on Authlib and `joserfc`.
- We supply DB-backed registration config (a `ToolConfAbstract` implementation) and cookie-based launch
  state (Decision 4). The library also lets us accept any deployment (Decision 6).
- It ships type information (`py.typed`), but its Flask classes are partly untyped, so `mypy` may need
  a few targeted ignores.
- Override these library defaults:
  - `check_iss_has_one_client()` must return `False` and `check_iss_has_many_clients()` `True`, since
    all Canvas-hosted schools share one issuer.
  - Pass in a `requests` session that sets a timeout. The library fetches LMS keys without one, so a
    stalled LMS could tie up a server process.
  - Require `exp` and `iat` in launch tokens (`set_jwt_verify_options()`, keeping `verify_aud` off, as the
    library checks the audience itself). By default, a token without `exp` is accepted.

### Decision 2: One `lti_registrations` table, evolved from `consumers`

`consumers` is renamed and extended. Each row is one connection from an LMS to the app, and may hold
1.1 credentials, 1.3 credentials, both, or neither (while waiting for the school to connect). A school
may have several.

```sql
-- One connection from an LMS to this app (a school may have several).
-- Holds LTI 1.1 credentials, LTI 1.3 credentials, both (while a school is transitioning), or
-- neither (before a new school has connected its LMS).
CREATE TABLE lti_registrations (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused: it is part of users' ext_ids
    name                  TEXT NOT NULL UNIQUE,  -- label shown in the admin UI
    llm_api_key           TEXT,
    model_id              INTEGER NOT NULL,
    created               DATETIME DEFAULT CURRENT_TIMESTAMP,

    -- LTI 1.3 connection: the first four are required, and are all set or all NULL
    lti13_issuer          TEXT,
    lti13_client_id       TEXT,
    lti13_auth_login_url  TEXT,
    lti13_key_set_url     TEXT
        CONSTRAINT lti13_all_or_none CHECK (
            (lti13_issuer IS NULL AND lti13_client_id IS NULL
             AND lti13_auth_login_url IS NULL AND lti13_key_set_url IS NULL)
            OR
            (lti13_issuer IS NOT NULL AND lti13_client_id IS NOT NULL
             AND lti13_auth_login_url IS NOT NULL AND lti13_key_set_url IS NOT NULL
             AND '' NOT IN (lti13_issuer, lti13_client_id, lti13_auth_login_url, lti13_key_set_url))
        ),
    lti13_auth_token_url  TEXT,  -- optional; not used yet; for LMS services (grades, rosters)
    lti13_lms_name        TEXT,  -- optional; as reported by the LMS during setup; for display only

    -- One-time setup link for LTI 1.3 (Dynamic Registration): both set or both NULL
    setup_token           TEXT,
    setup_expires         DATETIME
        CONSTRAINT setup_both_or_neither CHECK ((setup_token IS NULL) = (setup_expires IS NULL)),

    -- LTI 1.1 (deprecated; to be dropped).  A key without a secret can't launch, but still identifies users.
    lti11_key             TEXT,
    lti11_secret          TEXT
        CONSTRAINT lti11_secret_needs_key CHECK (
            lti11_secret IS NULL OR (lti11_secret != '' AND lti11_key IS NOT NULL)
        ),

    FOREIGN KEY(model_id) REFERENCES models(id)
);
CREATE UNIQUE INDEX lti_registrations_by_lti13 ON lti_registrations(lti13_issuer, lti13_client_id);
CREATE UNIQUE INDEX lti_registrations_by_setup_token ON lti_registrations(setup_token);
CREATE UNIQUE INDEX lti_registrations_by_lti11_key ON lti_registrations(lti11_key);
```

- A row with no credentials is valid: the admin creates it, with its LLM key and model, before the
  school connects. No launch can match it.
- The LMS's token URL is needed only for calling LMS services (grades, rosters), which are out of scope
  for now. We save it when the LMS supplies it, so that adding those later doesn't mean collecting it
  from every school. Schools will still have to approve the added permissions.
- `classes_lti.lti_consumer_id` becomes `lti_registration_id`. Classes are still unique on
  (registration, context ID).
- **Why:** queries keep one join and one path throughout, both launch versions find the same class
  without special code, and dropping the `lti11_` columns leaves close to the schema we would have
  designed from scratch.
- **Why not separate tables for 1.1 credentials, 1.3 credentials, and setup links?** They would replace
  the `CHECK`s with `NOT NULL` columns, but need more joins and multi-table saves. Security is about the
  same either way. Column prefixes, named constraints, and the dataclass below give most of the clarity.
- **Read rows through one frozen dataclass,** `LTIRegistration`, with the 1.3 fields grouped as
  `lti13: LTI13Credentials | None`. Code then asks whether `lti13` is `None` instead of testing columns,
  and `mypy` checks it. Billing and filter queries keep selecting just the columns they need.
- **No table rebuilds.** The uniqueness rules are separate indexes and the `CHECK`s are attached to columns
  so that SQLite's `RENAME`, `ADD COLUMN`, and `DROP COLUMN` are enough, both now and when 1.1 is removed.
  This keeps row IDs and the `AUTOINCREMENT` counter intact.
- **[verify]** Canvas sends the same context ID in 1.1 and 1.3. Its source uses the same function for
  both (April 2026). The mixed-course handling depends on this.
- **Each client ID is its own registration, with its own LLM API key and model.** A school can use one
  client ID for everyone, or several if some instructors have their own LLM keys. If it already has
  several 1.1 keys, each of those rows gets its own client ID.
- **Refuse launches that belong to another registration.** One Canvas 1.3 tool takes over links from
  every 1.1 tool on the same domain within its reach, so a client ID installed too broadly would
  create duplicate classes and bill the wrong LLM key. If the `lti1p1` claim's `oauth_consumer_key` is
  the `lti11_key` of a *different* registration, reject the launch before creating anything, log it,
  and say that the tool is set up incorrectly for this course. Launches without that key can't be
  checked, so the setup instructions must cover this too. (Temporary, removed with 1.1.)
- A registration never spans LMS sites: context IDs may collide between sites (e.g., two Moodles).
- Canvas's production, beta, and test sites have different issuers, so each needs its own row.

### Decision 3: Users are identified by registration and `sub`, linked to 1.1 accounts

1.3 users have `ext_id = "lti13:{registration_id}:{sub}"`. Email is not part of the ID. The prefix
keeps 1.3 IDs from colliding with 1.1 IDs, which share the same `auth_provider`.

- **Why not issuer and `sub`:** all Canvas-hosted schools share one issuer. The spec makes `sub`
  unique per issuer, but scoping by registration means a violation can't mix up users across schools.
- `auth_external` changes so that a user can have several external IDs: its primary key becomes
  `(auth_provider, ext_id)`, with an index on `user_id`.

**Account linking (temporary, removed with 1.1).** Without it, someone in a mixed course would get
two accounts depending on which link they click, splitting their history and letting a deactivated
user back in through the other account. On a 1.3 launch:

1. Look up the 1.3 ID. If found, use that account.
2. Otherwise, if the registration has a 1.1 key and the token has an `lti1p1` claim with a
   `user_id`, rebuild the 1.1 ID (`{lti11_key}_{user_id}_{email}`) and look that up. If found,
   attach the 1.3 ID to that account.
3. Otherwise, create a new account.
4. Whenever the 1.1 ID can be built and isn't yet stored, save it to the account too, so that a
   later 1.1 launch finds the same account. Never reassign an ID that belongs to another account.

The 1.1 ID must be built by the same function in both launch paths. A changed or withheld email
means no match and so a second account; we accept that.

**[verify]** Canvas sends `lti1p1.user_id` on every 1.3 launch, including menu and picker launches, and
it equals the 1.1 `user_id`. Canvas's docs describe the claim only for migrated content, but its source
(`lib/lti/messages/jwt_message.rb`, April 2026) adds it whenever a user's 1.1 and 1.3 IDs differ.

**No fallback when the claim is missing or doesn't match** (e.g., some merged Canvas users): the person
gets a second account. We don't match by email, because anyone able to set an arbitrary email in the
LMS could take over another account in the class, including an instructor's.

### Decision 4: Launch state is kept in signed values, not in the database

A 1.3 launch takes two requests, and the second is a POST from another site. State is signed with
`itsdangerous` (already installed with Flask) using the app's `SECRET_KEY`, with a different salt for each
use, so no table or cleanup is needed.

- **Launch cookie:** `/lti/login` sets one signed cookie per launch, named for its `state` and holding the
  `state` and nonce. It is **`SameSite=None; Secure; HttpOnly; Partitioned`** and used for nothing else.
  `/lti/launch` requires both values to match, which ties the token to the browser that started the login.
  - The server enforces a 5-minute limit from the signed timestamp; `max_age` only instructs the browser.
    Also reject tokens whose `iat` is more than 5 minutes old.
  - Clear the cookie on every launch response, including errors, with the same path and attributes it
    was set with; otherwise the browser may keep it.
- **Library integration:** small subclasses of `FlaskCookieService` and `FlaskSessionService` put the state
  and nonce in that cookie and check them. The library's other storage is disabled: by default it saves
  each validated token, including name and email, for 24 hours.
- **Picker record:** a signed hidden form field, valid for 1 hour, holding our user, class, and
  registration IDs, plus the deployment ID, return URL, and `data` value (if any). The picker page is
  rendered directly as the response to the launch POST, so the record never needs to be stored between
  requests. The instructor can read the record but not change it.
- **Accepted risk: launches are not strictly single-use.** Someone who copies a complete launch request
  (token *and* cookie) could replay it for up to 5 minutes and be logged in as that user. A token alone is
  useless. Anyone able to copy both could usually also copy the session cookie, which lasts far longer.
  Never log launch bodies or cookies. If certification or a school's security review requires strict replay
  detection, add a table of used nonces, written only after a launch validates.
  An instructor can also resubmit a picker form within the hour, but each submission rechecks their access.
- **The main session cookie must also be `Partitioned` in iframes.** Otherwise, some browsers would
  accept the launch and then show the next page as logged out. `GenEdSessionInterface` already sets
  `SameSite=None` for iframes; override `get_cookie_partitioned()` under the same condition. The
  cookie is unchanged outside iframes.
- **Why not the Flask session:** its `Lax` cookie isn't sent with cross-site POSTs. For the picker, the
  LMS's `data` value could exceed the ~4KB cookie limit, and two open pickers would overwrite each other.
- Chrome may briefly allow some cookies through on cross-site POSTs, so a quick test that passes is
  not proof. Check the cookie's attributes directly.

### Decision 5: Fixed launch URL; saved links keep their format

- All launches go through `/lti/launch`. It is the only redirect URI registered with the LMS.
- Saved links keep the current format: `/lti/?dl_table=…&dl_link=…&content_id=…`. In 1.3 this
  arrives as the signed `target_link_uri` claim. After validation, parse those three values from the
  claim (not `request.args`) and pass them to `_resolve_deep_link()`. Never redirect to the claim's URL.
- **Why:** links saved under 1.1 already use this format and may be launched through 1.3.
- Menu and picker launches use plain `/lti/` as their `target_link_uri` (Decision 9).
- `/lti/` must therefore remain a valid link identifier after the 1.1 launch code is gone. Say so in
  a code comment.

### Decision 6: Accept any deployment of a known registration

Accept any `deployment_id` once the token validates against a known issuer and client ID. Log it for
troubleshooting, but don't configure or store it on the registration.

- **Why:** course-by-course installs each get their own ID, and the signature and client ID already
  identify the registration.
- Revisit if one client ID is ever shared between schools (e.g., a global key issued by Instructure),
  since billing would then be ambiguous.

### Decision 7: Roles come from course-level roles only

Match exact URIs in the course (`membership`) vocabulary:

- `http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor` → `instructor`
- `http://purl.imsglobal.org/vocab/lis/v2/membership/Instructor#TeachingAssistant` → `instructor`
- Everything else (learners, observers, course designers, no course role) → `student`

Instructor or TA wins if there are several. Institution and system roles are ignored: an instructor
at the school may be a student in this course. As today, a role is saved only on a user's first
launch into a class, so later launches don't overwrite changes made in our app.

### Decision 8: New tab by default, iframes where the browser allows them

- Request a new tab wherever the LMS lets us (menu link and links added with the picker).
- If the launch cookie is missing, show a clear message suggesting a new tab or another browser.
- Known gap: the picker always opens in an iframe, so it may not work in browsers that block
  third-party cookies (e.g., Safari). Partitioned cookies (Decision 4) may narrow this gap
  **[verify]**. Platform Storage for the picker is a possible later addition.

### Decision 9: Schools connect with a one-time setup link

Setup uses [LTI Dynamic Registration](https://www.imsglobal.org/spec/lti-dr/v1p0), so the school pastes
one URL into its LMS and nobody copies client IDs or endpoints. Manual setup remains as a fallback.

**Flow**

1. Our admin creates a registration (name, LLM key, model), or opens an existing one that has only 1.1,
   and creates a setup link: `/lti/register/<token>`. They send it to the school.
2. The school's LMS admin pastes the link into Canvas (Apps, "Install a New App", LTI 1.3, Dynamic
   Registration) or Moodle (Manage tools, "Tool URL", "Add LTI Advantage"). The LMS opens it in an
   iframe, adding `openid_configuration` (a URL) and, usually, `registration_token`.
3. Our page shows the app, the registration's name, and the LMS it is connecting to, with a
   **Connect** button.
4. On Connect, we fetch the LMS's configuration, post our tool configuration to its registration
   endpoint, and save the issuer, client ID, endpoints (including the token URL), and LMS name on the
   registration.
5. Our page tells the LMS that it is finished (`org.imsglobal.lti.close`). The LMS admin then enables the
   tool and chooses which courses can use it.

- **Why:** it removes the wait for a client ID, the errors from copying values, and most of the
  differences between LMSs. Tying the link to an existing registration means the LLM key and model are
  already set, and lets a 1.1 school add 1.3 without changing its classes.
- **The link is a credential:** whoever uses it can spend the registration's LLM budget. The token is
  random (`secrets.token_urlsafe(32)`), works once, and expires after 30 days. Each registration has at
  most one link; creating another replaces it, and the admin can revoke it. It is stored readable, so the
  admin can copy it again.
- **Opening the page doesn't use up the link;** Connect does, by clearing the token atomically before
  contacting the LMS. Read the expiry before clearing. If the attempt fails, restore both values, but
  only where `setup_token IS NULL`, so that a newer link isn't overwritten. Then tell the user to delete any half-finished tool in the LMS before retrying.
- **No cookies or login are needed:** the token authorizes both requests, so third-party cookie blocking
  doesn't matter. Send `Referrer-Policy: no-referrer`, and never log either token.
- **Fetch LMS URLs safely,** since they come from the request. Do nothing until the setup token is
  confirmed valid. Then allow only HTTPS URLs that resolve to public addresses, with timeouts, a response
  size limit, and no redirects. Apply this to the configuration and registration endpoints, and require
  HTTPS for the endpoints we save. Development mode may allow local addresses.
- **Check the configuration belongs to its issuer,** as the Dynamic Registration spec requires.
  **[verify]** which hosts hosted Canvas uses for its issuer and configuration URL; its shared issuer
  may need a specific exception.
- **Reconnecting:** a link can also be made for a registration already on 1.3, e.g., when the school must
  recreate its tool. Require the same issuer, and warn that the old client ID stops working. A different
  LMS needs a new registration.

**Tool configuration.** One function supplies the values used both by Dynamic Registration and by
the manual config URL, so that they can't drift apart: login, launch, and JWKS URLs, placements, new-tab
setting, and public privacy level (name and email).

- `domain` is the app's own host, so that Canvas matches existing 1.1 links to the 1.3 tool.
- `target_link_uri` is `/lti/` for every placement, the same URL as the 1.1 tool's. Our 1.1 config
  sets no `domain`, so Canvas can find the associated 1.1 tool only by URL. With `/lti/launch`, menu
  and picker launches would lack the `oauth_consumer_key` that Decision 2's check needs.
- Request no service scopes, since grades and rosters are out of scope.

**Course availability.** Canvas lets an admin make the tool unavailable by default and add exceptions
for courses or sub-accounts. Schools with active 1.1 courses need clear instructions here (Phase 5).
**[verify]** what the default is after setup, and whether courses where the tool is unavailable keep
their 1.1 links.

**Manual fallback,** for an LMS or admin that can't use the link:

- The registration form accepts the 1.3 fields directly. **Canvas presets** for production, beta, and test
  fill in the issuer (`https://canvas[.beta|.test].instructure.com`) and endpoints
  (`https://sso[.beta|.test].canvaslms.com/api/lti/authorize_redirect` and `…/api/lti/security/jwks`).
- **`/lti/config.json`** gives Canvas its tool configuration when the school creates a developer key by
  hand. It replaces `config.xml`.

### Decision 10: One signing key pair per app

- One RSA key pair, stored in the app's database and created automatically when first needed (by the
  JWKS endpoint or a picker reply). A single-row table (`id INTEGER PRIMARY KEY CHECK (id = 1)`) with
  `INSERT OR IGNORE`, then a read, keeps concurrent processes from using different keys. The public
  half is served at `/lti/jwks.json`.
- The private key signs only our outgoing messages, never user logins, so one key per app is enough.
  It is stored unencrypted, like the API keys and secrets already there, and never shown in the UI.
- To replace the key, delete its row; a new one is created on next use. Don't cache the key in memory.
  Picker replies may fail until each LMS refreshes its cached copy, but launches and saved links are
  unaffected. Gradual replacement could be added later without changes by schools, as JWKS is a list.
- **TODO (later, separate work):** encrypt sensitive columns, including this key, `llm_api_key`, and
  `lti11_secret`.

---

## 3. Other requirements

**Launch validation**

- Accept only `LtiResourceLinkRequest` and `LtiDeepLinkingRequest`. The library also accepts privacy and
  submission-review launches, so reject those ourselves.
- **Class name:** use `context.label`, else `context.title`, else `context.id`.
- Reject launches with no context, with a message saying to launch from within a course.
- Reject launches with no `sub`, or with neither a name nor an email. The message should mention
  the LMS's privacy setting.
- Preserve current defaults: 0 query tokens for LTI users, with usage billed to the registration.

**Deep linking**

- The 1.3 reply is a signed JWT (form field `JWT`) with `content_items` as a plain JSON array:
  `{"type": "ltiResourceLink", "title": …, "url": …, "window": {"targetName": "_blank"}}`. The 1.1
  `@context`/`@graph` format is not used. The library's `DeepLinkResource` can't output `window`, so
  subclass it and extend `to_dict()`.
- The picker submits the selection (table, share link, and item ID) and its signed record (Decision 4) to
  our server. We check that the record's signature is valid, that it is unexpired and matches the
  session's current user and class, and that the user is an instructor there.
- We then look up the item in that class, recheck access as `_resolve_deep_link()` does, and build
  the content item ourselves. We sign the reply and return a page that auto-submits it to the LMS.
- `iss` and `client_id` come from the record's registration, and `deployment_id`, the return URL, and any
  `data` value from the signed record, never from unsigned form fields. Build the reply with the library's
  `DeepLink` class directly, since there is no saved token to reload.
- Only instructors may use the picker, as today.

**Clock differences**

- The library allows no leeway when checking token times
  ([issue #57](https://github.com/pymsglobal/pylti1p3next/issues/57)), so a launch can fail if the LMS's
  clock is slightly ahead of ours. Keep the server's clock synced, and log these failures distinctly
  from other invalid tokens.

**LMS signing keys**

- Don't cache an LMS's public keys, so launches keep working when it changes them. The library fetches
  them on each launch by default, so leave its caching off.

**Admin**

- On each registration, show its 1.3 status: not set up, waiting for the school (with the link, its
  expiry, and buttons to copy, replace, or revoke it), connected (with the LMS name and issuer), or
  working (at least one user has a 1.3 ID from it).
- Show short per-LMS instructions to send with the link.
- For manual setup, show the values a school needs (config URL, login and launch URLs, and JWKS URL) and
  where to enter them. Always give the JWKS URL, not a copy of the public key, which
  would stop working if the key changed.
- Save blank 1.3 fields and a blank 1.1 secret as `NULL`; the table rejects empty strings. Clearing the
  1.1 secret keeps `lti11_key`, which account linking and the wrong-registration check still need.
- `lti11_key` can't be edited after creation (as today), since existing users' 1.1 IDs contain it.
- Block deletion of a registration that has classes (as today). Users need no check: row IDs are
  never reused, so leftover external IDs are harmless.
- Allow the client ID and endpoints to be edited: users and classes depend on the registration's row
  ID, not on these. When a school re-creates its tool, use a new setup link or edit the client ID
  rather than adding a new registration. Warn only against pointing a registration in use at a different LMS.

---

## 4. Implementation

Tests are written within each phase, and the full suite stays green throughout.

### Phase 1: Canvas trial

Build a minimal, throwaway 1.3 launch. Check the basic flow first against the IMS reference tool
(`lti-ri.imsglobal.org`), which needs no Canvas access. The rest needs a Canvas site where someone can
create developer keys, with a course that already uses our 1.1 tool (likely a school's test site, with
help from its Canvas admin). Arrange this access early, as it may take a while.

**Confirm from the contents of a few real launches** (expected from Canvas's source, but hosted Canvas
could differ):

1. Context IDs match between 1.1 and 1.3 (Decision 2).
2. The `lti1p1` claim arrives on migrated links, menu launches, picker launches, and picker-created
   links, and its `user_id` matches the 1.1 one (Decision 3).
3. Role URIs for instructors and TAs are as expected (Decision 7).

**Find out by testing:**

4. New-tab, iframe, and picker launches work, and Canvas opens picker-created links in a new tab
   (Decision 8). Include Safari and other browsers that block third-party cookies, with both cookies
   partitioned, and check that the page *after* the launch is still logged in (Decision 4).
5. An existing 1.1 deep link launched through 1.3 keeps its query parameters (Decision 5).
6. What happens to 1.1 links, and to a course-level 1.3 install, when a course is copied (affects how
   long 1.1 stays in use, and whether instructors must reinstall each term).
7. A course-level 1.3 install leaves other courses' 1.1 links alone, and `oauth_consumer_key` in the
   `lti1p1` claim names the 1.1 key that the course was using, on menu and picker launches as well as
   migrated links (Decisions 2 and 9).
8. Dynamic Registration works from start to finish, including on Canvas's current Apps page. Record the
   issuer, configuration URL, and endpoints it gives, whether the resulting tool matches the one from
   `config.json` (placements, new tab, privacy level, domain), and whether instructors can still
   install it in single courses by client ID (Decision 9).
9. Which courses can use the tool right after setup, and what happens to 1.1 links in courses where it
   is unavailable (Decision 9).

**If 1 or 2 fails, revisit Decisions 2 and 3 before continuing.** If 8 fails on Canvas, use manual setup
there. Finish the trial before starting
Phase 3. Repeat the setup, basic launch, and deep-link checks on Moodle when a site is available, and before
announcing Moodle support.

### Phase 2: Schema, keys, and registration

Can be developed alongside Phase 1, but don't run its migration in production until trial items 1 and 2
are confirmed.

1. Migration and schema: `consumers` → `lti_registrations`, the `classes_lti` rename, the
   `auth_external` key change (which does need a rebuild), and the signing-key table.
   For `lti_registrations`, rename the table, rename `lti_consumer` to `name`, add the new columns and
   indexes, copy `name` to `lti11_key` and non-blank secrets to `lti11_secret`, then drop `lti_secret` and
   the redundant `consumers_idx`. `lti11_key` must be filled before `lti11_secret`, because of its `CHECK`.
2. Update everything that uses `consumers`: `llm.py`, `classes.py`, `instructor.py`, `app_data.py`
   (filter), `base.py` (startup check), `lti.py`, `admin/`, and the `data.py` files of
   `code_queries`, `language_help`, `paper_ideas`, and `tutors`.
   `reload_consumers()` must load only rows with both an `lti11_key` and a non-blank `lti11_secret`;
   `pylti` would otherwise accept launches signed with an empty secret.
3. Automatic key creation and `/lti/jwks.json`.
4. Registration form with status, setup links, manual 1.3 fields, the Canvas presets, setup values and
   instructions, and the editing/deletion guards.
5. The shared tool configuration and `/lti/config.json`.
6. `/lti/register/<token>`: confirmation page, safe LMS requests, saving the result, and errors.
   `pylti1p3next` has a `DynamicRegistration` base class, but it doesn't check the URLs or
   configuration it receives; use it only if adding those checks stays simple. Finish this step after
   trial item 8.

Test the migration against a populated database, including that existing 1.1 launches still find
their classes and users.

Test setup links against a mock LMS: success for a new registration and for an existing 1.1 one (keeping
its ID, LLM key, and classes); unknown, expired, revoked, and reused links; two simultaneous uses; LMS
errors (link still usable, nothing saved); disallowed URLs and redirects; mismatched issuer; and
reconnecting with the same or a different issuer.

### Phase 3: Launches and accounts

1. Add `pylti1p3next` (if Phase 2 didn't), with DB-backed registration lookup and cookie-based launch state.
2. `/lti/login` and `/lti/launch`, with validation, roles, and error messages.
3. The check for launches belonging to another registration, then class lookup, user lookup, and
   account linking.
4. Partitioned session cookie in iframes.

Test setup: a harness that signs ID tokens with a test RSA key and simulates the login redirect and
launch POST, plus a 1.3 registration in `tests/test_data.sql`. Port the 1.1 tests for roles, class
creation and renaming, and keeping users separate; keep the 1.1 versions until Phase 6.

Test: unknown issuer or client ID, bad signature, expired token, missing `exp`, old `iat`, state or
nonce mismatch, missing, expired, or altered launch cookie, resubmission after the cookie is cleared (on
success and on error), missing claims, institution-only Instructor role, session cookie attributes inside and
outside iframes, and mixed 1.1/1.3 launches (in either order) reaching the same class and, when the
`lti1p1` claim is present, the same account. Also test that a launch naming another registration's 1.1
key is refused and creates no class, user, or role.

### Phase 4: Deep linking

1. Picker launch, selection submission, and signed reply.
2. Saved-link launches, including links created under 1.1, with today's fallback message for links
   that can't be resolved.

Port the existing 1.1 deep-link tests to 1.3. Also test picker submissions with an expired,
altered, or missing record, or one issued to another user or class.

### Phase 5: Docs and rollout

1. Rewrite the Canvas and Moodle setup docs for both apps around the setup link, with new screenshots and
   manual setup as an appendix. Say early on that
   Canvas setup now needs a Canvas admin, and that admins not enrolled in a course will appear as
   students.
2. Advise schools on timing: an account-level install affects active courses immediately, so
   installing between terms is simplest. Otherwise, limit the tool to chosen courses using Canvas's
   availability settings, if trial item 9 confirms that this protects the others.
   A school with several client IDs must install each one only in the courses that should use its LLM
   key, never account-wide. To consolidate on one client ID, it must first finish its old courses and
   remove their 1.1 tools.
3. Review the privacy/DPIA docs for changes in LTI data handling.
4. Try it with one school, then announce it more widely with a planned end date for 1.1.

### Phase 6: Remove 1.1

Start only when logs show no recent 1.1 launches; copied courses may keep some going.

- Remove `pylti`, `PYLTI_CONFIG`, `reload_consumers()`, the 1.1 launch code, `config.xml`, account
  linking, the check for launches belonging to another registration, and the 1.1 tests with their
  `oauthlib` dependencies.
- Drop `lti11_secret` (its `CHECK` goes with it), then the `lti11_key` index, then `lti11_key`. No table
  rebuild is needed.
- Keep rows for schools that never moved to 1.3, so their old classes still have an owner.
- Keep `/lti/` working as a link identifier (Decision 5).

---

## 5. Verification

- `pytest`, `mypy`, `ruff check --fix`, and `djlint src` after each phase.
- Basic launch and deep linking against the IMS reference tool.
- Before rollout, an end-to-end check on real Canvas and Moodle sites: setup link, launch, class and account
  creation, picker, saved link, and the fallback for a broken link.

## 6. Risks

- **The Canvas assumptions are wrong:** tested first, in Phase 1.
- **Dynamic Registration differs between LMSs or changes:** tested in Phase 1, with manual setup as the
  fallback.
- **The library stalls or has a vulnerability:** pinned version, watch upstream, fork or fall back
  to Authlib if necessary.
- **Browsers restrict third-party cookies further:** new-tab launches are the default; Platform
  Storage remains an option for the picker.

## 7. References

- [LTI 1.3 core](https://www.imsglobal.org/spec/lti/v1p3/)
- [Deep Linking 2.0](https://www.imsglobal.org/spec/lti-dl/v2p0)
- [Dynamic Registration](https://www.imsglobal.org/spec/lti-dr/v1p0)
- [LTI 1.1 → 1.3 migration guide](https://www.imsglobal.org/spec/lti/v1p3/migr)
- [Canvas: launch overview](https://developerdocs.instructure.com/services/canvas/external-tools/lti/file.lti_launch_overview)
- [Canvas: Dynamic Registration](https://developerdocs.instructure.com/services/canvas/external-tools/lti/file.registration)
- [Canvas: app availability and exceptions](https://community.instructure.com/en/kb/articles/664271-how-do-i-manage-app-availability-and-exceptions-in-canvas-apps)
- [Canvas: developer key configuration](https://developerdocs.instructure.com/services/canvas/external-tools/lti/file.lti_dev_key_config)
- [Canvas: 1.1 → 1.3 migration](https://developerdocs.instructure.com/services/canvas/external-tools/lti/file.lti_1_1_to_1_3_migration)
- [Canvas: migration checklist](https://documentation.instructure.com/doc/api/file.lti_1_3_development_and_migration_checklist.html)
- [SameSite cookie recipes](https://web.dev/articles/samesite-cookie-recipes)
