# LTI 1.3 Migration Plan

Status: **Phase 0 is complete and deployed (2026-12-28). Next: build the core 1.3 launch code
and run the Canvas and Moodle trials (Phase 1).**
Items marked **[verify]** are assumptions for the trials to confirm. Trial items 1-3 must pass before the
Phase 2 migration is merged; Phase 1 says what each other item blocks. Last checked against the code
on 2026-12-28 (the Phase 0 changes, on top of `cfd3096`).

---

## 1. Goal and scope

Add LTI 1.3 to the framework (`src/gened/`, so both CodeHelp and Starburst benefit) using
`pylti1p3next`, then retire LTI 1.1 (`pylti`) once it is no longer in use.

- **Platforms:** Canvas (primary; nearly all current users) and Moodle must work. Others are
  best-effort, if demanded.
- **Scale:** about five active connections, two of them on Moodle.
- **In scope:** LMS-initiated launches, deep linking (picking content to link from the LMS), and manual
  setup. Setup by Dynamic Registration comes later, after manual setup has shipped (Decision 9).
- **Out of scope:** roster sync (NRPS), grade passback (AGS), data-privacy launches, and Platform
  Storage. Launches must tolerate the related claims and ignore them.
- **CodeHelp and Starburst are separate tools.** Each needs its own registration, client ID, LMS approval,
  signing key, migration run, and setup docs.

### Timeline

Canvas sets the deadlines:

- **December 2027:** Canvas [plans to retire LTI 1.1](https://www.instructure.com/resources/blog/what-we-shared-october-2026-new-next-showcase).
- **July 2027:** Canvas reportedly blocks new 1.1 installs, and lets schools turn off 1.1
  entirely. See Instructure's
  [migration page](https://community.instructure.com/en/kb/articles/664883-lti-migration-project-key-information-for-users),
  including whether copying a course with a 1.1 tool counts as a new install.
- We found no announced end date for 1.1 in Moodle.

Targets: trial in January 2027; one school piloting in spring 2027; docs published and all schools
contacted before spring term ends; schools on 1.3 for fall 2027; 1.1 finished on Canvas by December 2027.

### Rollout policy

- New registrations use 1.3. Existing classes stay on 1.1 as far as the LMS allows, and we do no
  bulk data migration.
- Schools keep their 1.1 tool installed, alongside 1.3, until its courses finish.
- **Mixed courses are expected.** Where a 1.3 tool matching our 1.1 tool's URL is available, Canvas
  launches existing 1.1 module items, assignments, and editor links through 1.3, while the 1.1 course menu
  link keeps launching 1.1. Making an account-level tool available affects every course below it.
  Decisions 2 and 3 make both kinds of launch reach the same class and user.
- **Moodle can also switch old links.** Links with no configured tool are matched to a site-wide tool by
  URL, and its Dynamic Registration offers to upgrade an existing tool in place.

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
    stalled LMS could tie up a server process. The session must also apply the safe-fetch rules (see
    "LMS signing keys").
  - Require `exp` and `iat` in launch tokens (`set_jwt_verify_options()`, keeping `verify_aud` off, as the
    library checks the audience itself). By default, a token without `exp` is accepted.
- Don't use its HTML helpers (`get_response_form_html()`, `output_response_form()`, `do_js_redirect()`):
  they insert URLs unescaped.
- Some malformed tokens or key sets raise errors other than `LtiException` (e.g., `KeyError`). The launch
  view must turn these into the normal error page too. Never log or show the library's exception text,
  which can contain the raw response from the LMS.

### Decision 2: One `lti_registrations` table, evolved from `consumers`

`consumers` is renamed and extended. Each row is one connection from an LMS to the app, and may hold
1.1 credentials, 1.3 credentials, both, or neither (while waiting for the school to connect). A school
may have several.

```sql
-- One connection from an LMS to this app (a school may have several).
-- Holds LTI 1.1 credentials, LTI 1.3 credentials, both (while a school is transitioning), or
-- neither (before a new school has connected its LMS).
CREATE TABLE lti_registrations (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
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
    lti13_last_launch     DATETIME,

    -- LTI 1.1 (deprecated; to be dropped).  A key without a secret can't launch, but still identifies users.
    lti11_key             TEXT,
    lti11_secret          TEXT
        CONSTRAINT lti11_secret_needs_key CHECK (
            lti11_secret IS NULL OR (lti11_secret != '' AND lti11_key IS NOT NULL)
        ),
    lti11_last_launch     DATETIME,

    FOREIGN KEY(model_id) REFERENCES models(id)
);
CREATE UNIQUE INDEX lti_registrations_by_lti13 ON lti_registrations(lti13_issuer, lti13_client_id);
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
- **Why not separate tables for 1.1 and 1.3 credentials?** They would replace
  the `CHECK`s with `NOT NULL` columns, but need more joins and multi-table saves. Security is about the
  same either way. Column prefixes, named constraints, and the dataclass below give most of the clarity.
- **Read rows through one frozen dataclass,** `LTIRegistration`, with the 1.3 fields grouped as
  `lti13: LTI13Credentials | None`. Code then asks whether `lti13` is `None` instead of testing columns,
  and `mypy` checks it. Billing and filter queries keep selecting just the columns they need.
- **No table rebuilds.** The uniqueness rules are separate indexes and the `CHECK`s are attached to columns
  so that SQLite's `RENAME`, `ADD COLUMN`, and `DROP COLUMN` are enough, both now and when 1.1 is removed.
  This keeps row IDs and the `AUTOINCREMENT` counter intact.
- **[verify]** Canvas sends the same context ID in 1.1 and 1.3. Its source uses the same function for
  both (April 2026). The mixed-course handling depends on this. Moodle uses the course ID for both.
- **Each client ID is its own registration, with its own LLM API key and model.** A school can use one
  client ID for everyone, or several if some instructors have their own LLM keys. If it already has
  several 1.1 keys, each of those rows gets its own client ID.
- **Refuse launches that belong to another registration.** One Canvas 1.3 tool takes over links from
  every 1.1 tool on the same domain within its reach, so a client ID installed too broadly would
  create duplicate classes and bill the wrong LLM key. If the `lti1p1` claim's `oauth_consumer_key` is
  the `lti11_key` of a *different* registration **that still has an `lti11_secret`**, reject the launch
  before creating anything, log it, and say that the tool is set up incorrectly for this course. Launches
  without that key can't be checked (including all from Moodle), so the setup instructions must cover this
  too. (Temporary, removed with 1.1.)
- **Clearing a 1.1 secret retires its key from that check.** Canvas's source shows that it can keep sending
  the key of a *deleted* 1.1 tool, so without this, a school that consolidated its keys would have valid
  launches refused indefinitely. Clear it only once that key's courses are finished.
- A registration never spans LMS sites: context IDs may collide between sites (e.g., two Moodles).
- Canvas's production, beta, and test sites have different issuers, so each needs its own row.

### Decision 3: Users are identified by registration and `sub`, linked to 1.1 accounts

1.3 identities get their own table. Email is not part of the identity.

```sql
CREATE TABLE auth_lti (
    registration_id  INTEGER NOT NULL,
    sub              TEXT NOT NULL,  -- user ID from the LMS
    user_id          INTEGER NOT NULL,
    created          DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (registration_id, sub),
    FOREIGN KEY(registration_id) REFERENCES lti_registrations(id),
    FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE INDEX auth_lti_by_user ON auth_lti(user_id);
```

- **Why not issuer and `sub`:** all Canvas-hosted schools share one issuer. The spec makes `sub`
  unique per issuer, but scoping by registration means a violation can't mix up users across schools.
- **Why not `auth_external`:** it holds one ID per user, so linked accounts would need its primary key
  changed and the table rebuilt. A separate table also uses a real foreign key instead of a registration
  ID inside a string. `auth_external` stays as it is, and holds a user's 1.1 ID, if any.
- User deletion (`delete_user_data()` in `data_deletion.py`) must also delete the user's `auth_lti` rows.
  Otherwise, a deleted user's next launch would find their old, deleted account and not log them in.
- 1.3 users keep the `lti` auth provider.

**Account linking (temporary, removed with 1.1).** Without it, someone in a mixed course would get
two accounts depending on which link they click, splitting their history and letting a deactivated
user back in through the other account. On a 1.3 launch:

1. Look up (registration, `sub`) in `auth_lti`. If found, use that account.
2. Otherwise, if the registration has a 1.1 key, rebuild the 1.1 ID (`{lti11_key}_{user_id}_{email}`)
   and look that up in `auth_external`. `user_id` is the `lti1p1` claim's `user_id` if present, and
   **`sub` if not**. If found, add an `auth_lti` row for that account.
3. Otherwise, create a new account.
4. Whenever the 1.1 ID can be built, make it the account's `auth_external` ID (adding or updating its one
   row), so that a later 1.1 launch finds the same account. Never take an ID that belongs to another
   account.

- **Why fall back to `sub`:** the [migration guide](https://www.imsglobal.org/spec/lti/v1p3/migr) (6.1) lets
  an LMS omit `user_id` when it equals `sub`. Moodle uses the same user ID for both and appears never to
  send the claim **[verify]**, so without this every existing Moodle user would get a second account.
- Both launch paths must build the 1.1 ID with `make_ext_id()` (in `v11.py`). It keeps a missing email (the
  text `None`) distinct from an empty one, so the 1.3 path must pass it the same value that 1.1 would. Test
  both (the 1.1 tests cover only a missing one).
- `ext_login_update_or_create()` finds and creates by a single ID, so it needs restructuring. A launch
  with no name or email must not erase the one we have.

**[verify]** Canvas sends `lti1p1.user_id` on every 1.3 launch where it differs from `sub`, including menu
and picker launches, and it equals the 1.1 `user_id`. Its source (`lib/lti/messages/jwt_message.rb`, April
2026) does this, though its docs describe the claim only for migrated content.

**If nothing matches** (e.g., some merged Canvas users, or an email changed or withheld before the first 1.3
launch), the person gets a second account. We accept that. We don't match by email, because anyone able to
set an arbitrary email in the LMS could take over another account in the class, including an instructor's.

### Decision 4: Launch state is kept in signed values, not in the database

A 1.3 launch takes two requests, and the second is a POST from another site. State is signed with
`itsdangerous` (already installed with Flask) using the app's `SECRET_KEY`, with a different salt for each
use, so no table or cleanup is needed.

- **Launch cookie:** `/lti/login` sets one signed cookie per launch, named for its `state` and holding the
  `state` and nonce. It is **`SameSite=None; Secure; HttpOnly; Partitioned`** and used for nothing else.
  `/lti/launch` requires both values to match, which ties the token to the browser that started the login.
  - The server enforces a 5-minute limit from the signed timestamp; `max_age` only instructs the browser.
    This also limits the token's age, since it must carry the cookie's nonce. Don't add a separate limit
    on `iat`: Canvas may set it several minutes before sending the token.
  - It also holds the registration ID, which must match the token's registration.
  - Clear the cookie on every launch response, including errors, with the same path and attributes it
    was set with; otherwise the browser may keep it.
- **Library integration:** small subclasses of `FlaskCookieService` and `FlaskSessionService` put the state
  and nonce in that cookie and check them. The library's other storage is disabled: by default it saves
  each validated token, including name and email, in the Flask session cookie.
- **CSRF protection:** `/lti/login` (GET and POST) and `/lti/launch` receive cross-site POSTs, so they need
  `@allow_cross_origin` (`csrf.py`). No other new route may have it, including the picker submission.
- **Clear the session** after a launch validates and before logging the user in, so nothing is left from
  an earlier user or 1.1 launch.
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
  cookie is unchanged outside iframes. Browsers may hold an old, unpartitioned cookie of the same name and
  send both, so either change `SESSION_COOKIE_NAME` in that release (logging everyone out once) or show in
  the trial that it isn't needed.
- **Why not the Flask session:** its `Lax` cookie isn't sent with cross-site POSTs. For the picker, the
  LMS's `data` value could exceed the ~4KB cookie limit, and two open pickers would overwrite each other.
- Chrome may briefly allow some cookies through on cross-site POSTs, so a quick test that passes is
  not proof. Check the cookie's attributes directly.

### Decision 5: Fixed launch URL; saved links keep their format

- All launches go through `/lti/launch`. It is the only redirect URI registered with the LMS.
- Saved links keep the current format: `/lti/?dl_table=…&dl_link=…&content_id=…`. In 1.3 this
  arrives as the signed `target_link_uri` claim. After validation, parse the query args from the
  claim (not `request.args`) and pass them to `redirect_into_app()`. Never redirect to the claim's URL.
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
  third-party cookies. Partitioned cookies (Decision 4) should limit this to older browsers: they are
  listed as supported in Chrome 114+, Firefox 141+, and Safari 26.2+ **[verify]**. The picker's error
  message should name browsers that work, as it can't be opened in a new tab. Platform Storage for the
  picker is a possible later addition.

### Decision 9: Manual setup first, Dynamic Registration later

With about five connections to move, manual setup is enough to start with, and it is needed as a fallback
anyway. Dynamic Registration can be added later without changing anything here.

**Manual setup**

- **Canvas:** a Canvas admin creates a developer key from our **`/lti/config.json`** URL (which replaces
  `config.xml`), makes the tool available, and sends us the client ID. **Presets** for production, beta,
  and test fill in the issuer (`https://canvas[.beta|.test].instructure.com`) and endpoints
  (`https://sso[.beta|.test].canvaslms.com/api/lti/authorize_redirect` and `…/api/lti/security/jwks`).
- **Moodle:** an admin adds a tool using our tool, login, launch, and JWKS URLs, and sends us the client ID
  and site URL. A preset builds the issuer and endpoints from the site URL **[verify]**. The instructions
  must cover sharing the user's name and email (both off by default), opening in a new window, and showing the
  tool to teachers. Recommend a site-level tool: teachers can add a 1.3 tool to their own course, but Moodle
  gives such a tool a new client ID when it restores the course as a new one, and we would refuse its launches.

**Tool configuration.** One function supplies the values, so that `config.json`, the setup instructions, and
(later) Dynamic Registration can't drift apart: login, launch, and JWKS URLs, placements, new-tab setting,
and public privacy level (name and email). Canvas uses different field names for the last three in
`config.json` and Dynamic Registration, so share the values, not the structure.

- **The tool-level `target_link_uri` must be `/lti/`,** the same URL as the 1.1 tool's, and so must every
  placement's. Canvas matches links to tools by exact URL, then by URL without query parameters, then by
  domain, and prefers 1.3 only within a step. With another URL, existing links would stay on 1.1, and menu
  and picker launches would lack the `oauth_consumer_key` that Decision 2's check needs. Pin this with a test.
- `domain` is the app's own host.
- Request no service scopes, since grades and rosters are out of scope.

**Course availability.** Canvas lets an admin make the tool unavailable by default and add exceptions
for courses or sub-accounts.

- **[verify]** New tools start as *not available*, and courses where the tool is unavailable keep launching
  1.1. Canvas's source says so, but behind a feature flag. The instructions need a "make it available" step.
- **Exceptions reportedly aren't copied with a course [verify],** so per-course access must be set up again
  each term. Recommend one registration per school, available account-wide or by sub-account, where possible.

**Later: setup links with Dynamic Registration**

Settle the details when building this. The requirements so far:

- Our admin creates a one-time link, `/lti/register/<token>`, for a registration. The school pastes it into
  its LMS and confirms on our page. We then exchange configurations with the LMS using
  [Dynamic Registration](https://www.imsglobal.org/spec/lti-dr/v1p0) and save the result.
- **The link is a powerful credential.** Whoever uses it can spend the registration's LLM budget. If the
  registration already has classes, their LMS could also claim to launch into those classes as an
  instructor, or as existing users.
- **So we approve any connection to a registration that has classes, a 1.1 key, or 1.3 credentials.** It is
  saved as pending, and no launches are accepted through it until our admin has reviewed the LMS name,
  issuer, and endpoints. An existing connection keeps working meanwhile. A new, empty registration can
  connect without approval.
- Tokens are random, single-use, revocable, and expire after about 7 days. Save the result and clear the
  token in one `UPDATE` that checks the token is still current, so a failed attempt leaves the link usable.
- Set and compare the expiry in SQL. Python's stored datetimes and SQLite's `datetime('now')` differ in
  format, which can make text comparisons wrong by up to a day.
- Apply the safe-fetch rules (see "LMS signing keys") to every LMS URL, and do nothing until the token is
  confirmed valid.
- The configuration URL's host must match the issuer's. Hosted Canvas needs no exception, though its
  endpoints are on another host (`sso…`).
- Never log the setup token, `registration_token`, or configuration URL (which can contain the latter), and
  keep them out of proxy logs. Use `Referrer-Policy: same-origin`; `no-referrer` would make some browsers
  fail our CSRF check. The Connect form must not be exempt from that check.
- New columns can be added with `ADD COLUMN`.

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
  Replace it if an unencrypted copy of the database leaks.
- **TODO (later, separate work):** encrypt sensitive columns, including this key, `llm_api_key`, and
  `lti11_secret`. Do this before adding grades or rosters, which the key would give access to.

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
- Record the time of each successful launch in `lti11_last_launch` or `lti13_last_launch`.
- **Errors:** use one page for all failed 1.3 launches, with a plain-language cause, what to try, whom to
  contact, and a short reference code. Log the same code with the reason and whichever of the registration,
  issuer, client, deployment, and context IDs are known.

**Deep linking**

- The 1.3 reply is a signed JWT (form field `JWT`) with `content_items` as a plain JSON array:
  `{"type": "ltiResourceLink", "title": …, "url": …, "window": {"targetName": "_blank"}}`. The 1.1
  `@context`/`@graph` format is not used. The library's `DeepLinkResource` can't output `window`, so
  subclass it and extend `to_dict()`.
- Use the library only to sign the reply (`get_response_jwt()`). Auto-submit it from our own template, with
  a visible button as a fallback. Require the return URL to be HTTPS, checked before signing the picker
  record. Omit the reply's `data` claim if the LMS sent none (the library sends `null`).
- The picker submits the selection (table, share link, and item ID) and its signed record (Decision 4) to
  our server. We check that the record's signature is valid, that it is unexpired and matches the
  session's current user and class, and that the user is an instructor there.
- We then look up the item in that class and recheck access with `resolve_deep_link()`, and build the content
  item ourselves. It takes the selection under the saved links' argument names (`dl_table`, `dl_link`,
  `content_id`), raises `DeepLinkError` if the item can't be used, and returns `None` if a value is missing;
  reject the submission in either case. We sign the reply and return a page that auto-submits it to the LMS.
- `iss` and `client_id` come from the record's registration, and `deployment_id`, the return URL, and any
  `data` value from the signed record, never from unsigned form fields. Build the reply with the library's
  `DeepLink` class (not ours of the same name) directly, since there is no saved token to reload.
- We sign on submission, not when the picker is shown, because Canvas rejects replies more than 5 minutes old.
- Only instructors may use the picker, as today. Check the role *stored in our app*, not the LMS's claim.

**Clock differences**

- The library allows no leeway when checking token times
  ([issue #57](https://github.com/pymsglobal/pylti1p3next/issues/57)), so a launch can fail if the LMS's
  clock is slightly ahead of ours. Keep the server's clock synced, and log these failures distinctly
  from other invalid tokens.

**LMS signing keys**

- Don't cache an LMS's public keys, so launches keep working when it changes them. The library fetches
  them on each launch by default, so leave its caching off.
- **Safe-fetch rules for LMS URLs,** which anyone can trigger with a launch: HTTPS only, public addresses
  only, no redirects, a response size limit, and a limit on total time (a `requests` timeout alone doesn't
  give one). Development mode may allow local addresses.

**Admin**

- On each registration, show its 1.3 status (not set up, connected, or working, meaning at least one launch)
  and the time of the last launch for each version.
- Show short per-LMS instructions to send to the school.
- Show the values a school needs (config URL, login and launch URLs, and JWKS URL) and
  where to enter them. Always give the JWKS URL, not a copy of the public key, which
  would stop working if the key changed.
- Save blank 1.3 fields and a blank 1.1 secret as `NULL`; the table rejects empty strings. Clearing the
  1.1 secret keeps `lti11_key`, which account linking still needs.
- Check for duplicate names, duplicate client IDs, and partly filled 1.3 fields, and flash a message.
  Today's form gives a 500 error for a duplicate name.
- Allow 1.3 launches to be turned off for a registration without losing its credentials. (Add a column.)
- `lti11_key` can't be edited after creation (as today), since existing users' 1.1 IDs contain it.
- Block deletion of a registration that has classes (as today) or `auth_lti` rows.
- Allow the client ID and endpoints to be edited: users and classes depend on the registration's row
  ID, not on these. When a school re-creates its tool, edit the client ID rather than adding a new
  registration. Warn only against pointing a registration in use at a different LMS.

---

## 4. Implementation

Tests are written within each phase, and the full suite stays green throughout.

### Phase 0: Preparation (complete; deployed 2026-12-28)

None of this depends on the trial. It added one column, which the previous code ignores.

1. **Record 1.1 launches.** `consumers.last_launch` is updated on each successful launch and shown in the admin
   table. Before this, launches were logged only at `debug`, which production doesn't keep, so we couldn't
   tell which connections were in use. An empty value means no launch *since this was deployed*.
2. **Separate shared logic from 1.1 code.** Now separate:
   - a version-neutral launch dataclass, used by class and role setup (each version finds or creates its own user);
   - the picker's list of items (`get_deep_link_sections()`) from its 1.1 page and JSON;
   - `resolve_deep_link()`'s lookup and access checks from its URL building (it and the picker already
     share `get_available_config_tables()` and `get_available_share_links()` from `component_registry.py`;
     1.3 should use them too);
   - saved-link URLs (`DeepLink.launch_url`), built without using the 1.1 view's endpoint name.

   Behavior changed in two ways. Launches that don't open specific content now land on the page for the
   user's role *stored in our app*, not the one the LMS sent. The 1.1 picker's page moved to
   `/lti/content_select`, and still requires a stored instructor role.
3. **Arrange the module** as a `gened/lti/` package, so that Phase 6 mostly deletes whole files:

   ```
   __init__.py       blueprint
   registrations.py  LTIRegistration, lookups, signing key
   launch.py         class, role, and session setup; redirect into the app (both versions)
   deep_links.py     list of items, lookup and access checks, link URLs (both versions)
   v13.py            1.3 login, launch, and picker reply
   setup.py          tool configuration, config.json
   v11.py            1.1 launch, reload_consumers(), config.xml, 1.1 picker page and format
   transition.py     account linking and the wrong-registration check
   ```

   Only `__init__.py`, `launch.py`, `deep_links.py`, and `v11.py` exist so far; add the others when they have
   content.
4. **Check the Moodle docs.** The docs didn't work on any supported version (4.5+). Both
   apps' pages are rewritten, with new screenshots, and following them on a local Moodle 5.3 gave working 1.1
   launches for a teacher, TA, and student.
   - Since 4.3, activities can't be configured by hand. A teacher adds a course tool (**More > LTI External
     tools**), then adds activities from it. Teachers may do this by default.
   - Course tools share neither name nor email by default (the old form shared both), and we reject launches with
     neither. The docs now say to set both to "Always".
   - Existing hand-configured activities should keep working (per Moodle's source; not tested), but their tool
     settings are locked.
   - **The 1.1 picker doesn't work on Moodle:** it opens, but Moodle rejects our reply because it has no OAuth
     signature. The docs don't mention the picker. The signed 1.3 reply (Phase 4) should fix this.

### Phase 1: Core launch code and trials

No 1.3 code exists yet. This phase writes the parts that don't depend on the trial results (login, token
validation, cookies, signing) and uses them to find out what real LMSs send and how they behave. **This is real
code, written to be kept,** on a branch of this codebase, so the existing 1.1 code is there too.

For now, a 1.3 launch stops after validation and shows what it received. It creates no users or classes, logs no
one in to the app, and doesn't change the database schema. Class matching and account linking do depend on the
results, so they wait for Phase 3.

The launch code stays unmerged and out of production until Phase 3 completes it. A 1.3 tool on the production domain
could take over real 1.1 links, and how to limit that is one of the things being tested (items 7 and 8).

Mark each step `[x]` when done, with the date and a short note of the result. For trial items, note the LMS
too. Leave out names, emails, and tokens.

**Step A: Write the core launch code**

To keep (in `gened/lti/v13.py`, with tests):

- [ ] **A1.** `/lti/login` and `/lti/launch`, using `pylti1p3next` with the overrides in Decision 1, the launch cookie
  in Decision 4, and validation of the token and message type. (All items)
- [ ] **A2.** The partitioned session cookie in iframes (Decision 4). (Item 4)
- [ ] **A3.** `/lti/jwks.json`, and the signed picker reply with its auto-submit page. (Items 2, 4, and 6)
- [ ] **A4.** Tests: the signing harness, and those listed under Phase 3 for tokens, state, and cookies.

Temporary (keep it separate from the code above, so that it is easy to replace):

- [ ] **A5.** Registrations and the signing key read from local configuration. Phase 2 moves both to the database.
- [ ] **A6.** A results page showing the token's claims, including the query parameters of `target_link_uri`, with a
  link to a second page that shows whether the session survived. Phase 3 replaces it. (Items 1-6)
- [ ] **A7.** A dummy picker offering one fixed link, in the saved-link format. Phase 4 replaces it. (Items 2, 4,
  and 6)
- [ ] **A8.** A way to see the context ID, user ID, and roles from 1.1 launches, for comparison. (Items 1-3)

**Step B: Set up the test sites**

- [ ] **B1.** An HTTPS test server, reachable by Canvas, running this branch with its own database. Add a 1.1
  consumer there as usual. The same server must handle both 1.1 and 1.3, because Canvas matches 1.1 links to a
  1.3 tool by URL and domain. No production connection is needed.
- [ ] **B2.** IMS reference tool (`lti-ri.imsglobal.org`): a mock LMS for checking the basic flow without real LMS
  access. Optional; skip it if it is down or awkward to use.
- [ ] **B3.** Moodle: a local container, which needs no outside help. A Podman pod with
  `moodlehq/moodle-php-apache:8.4`, `postgres:17`, and Moodle 5.3 worked for Phase 0. It needs `composer install
  --no-dev`, `max_input_vars=5000`, and `APACHE_DOCUMENT_ROOT` set to Moodle's `public/` folder.
- [ ] **B4.** Canvas: our own institution's site, with IT's help, in January 2027. It needs a Canvas admin who can
  create developer keys, and a test course with test users. If this isn't possible by mid-February, use a
  self-hosted Canvas for what it can cover.
- [ ] **B5.** In the Moodle and Canvas test courses, install the test server's **1.1** tool first, add links
  (including a deep link, on Canvas), and launch them to record the 1.1 values. Then install the 1.3 tool. For
  these trials, an "existing 1.1 link" is just one made before the 1.3 tool was installed.
  Finish A3 and A5 before installing the 1.3 tool: the LMS asks for our JWKS URL during setup, though our key is
  used only for picker replies.

**Step C: Run the trials**

Check the basic flow on the reference tool or Moodle before using Canvas. IT's time is limited, so on Canvas do
items 1-5 first.

*Must pass before the Phase 2 migration is merged* (from the contents of a few real launches):

- [ ] **Item 1.** Context IDs match between 1.1 and 1.3 (Decision 2).
- [ ] **Item 2.** The 1.1 user ID can be recovered (Decision 3). On Canvas, the `lti1p1` claim arrives on migrated
  links, menu launches, picker launches, and picker-created links, and its `user_id` matches the 1.1 one. On
  Moodle, `sub` does.
- [ ] **Item 3.** Role URIs for instructors and TAs are as expected (Decision 7).

*Needed for Phases 3 and 4:*

- [ ] **Item 4.** New-tab, iframe, and picker launches work, and Canvas opens picker-created links in a new tab
  (Decision 8). Include Safari, Firefox, and the Canvas mobile apps, with both cookies partitioned, and
  check that the page *after* the launch still has its session (Decision 4).
- [ ] **Item 5.** An existing 1.1 deep link launched through 1.3 keeps its query parameters (Decision 5).
- [ ] **Item 6.** `oauth_consumer_key` in the `lti1p1` claim names the 1.1 key that the course was using, on menu and
  picker launches as well as migrated links. Note what it contains after the 1.1 tool is deleted (Decision 2).

*Needed for Phase 5* (mostly LMS setup, with the same code):

- [ ] **Item 7.** Which courses can use the tool right after setup, and whether courses where it is unavailable keep
  launching 1.1 (Decision 9).
- [ ] **Item 8.** What happens to 1.1 links, a course-level 1.3 install, and an availability exception when a course
  is copied. Also check that a course-level install leaves other courses' 1.1 links alone.
- [ ] **Item 9.** Turning off or removing the 1.3 tool returns links to 1.1 (see "Backing out").

**Step D: Apply the results**

- [ ] **D1.** Update the decisions above to match the results, and resolve their **[verify]** marks. **If item 1 or 2
  fails, revisit Decisions 2 and 3 before continuing.**
- [ ] **D2.** Once items 1-3 pass, clear the Phase 2 migration for merging.
- [ ] **D3.** Keep the test server and sites for the end-to-end checks in Phases 3 and 4.

### Phase 2: Schema, keys, and registration

Can be developed alongside Phase 1, but **keep it on an unmerged branch until trial items 1-3 pass.** The
container runs `flask migrate --auto` at startup, so merging it means the next deployment migrates
production. Set the migration's date when merging.

1. Migration and schema: `consumers` → `lti_registrations`, the `classes_lti` rename, and the `auth_lti` and
   signing-key tables.
   - Rename the table, rename `lti_consumer` to `name` and Phase 0's last-launch column to
     `lti11_last_launch`, add the new columns and indexes, copy `name` to `lti11_key` and non-blank secrets
     to `lti11_secret`, then drop `lti_secret` and the redundant `consumers_idx`. `lti11_key` must be filled
     before `lti11_secret`, because of its `CHECK`.
   - Recreate the `classes_lti_by_consumer_context` index under a name without "consumer".
   - Use an explicit `BEGIN`/`COMMIT`, with `PRAGMA foreign_keys = OFF` before it. `flask migrate` adds no
     transaction, so a failure would otherwise leave the database half-migrated.
2. Update everything that uses `consumers`: `llm.py`, `classes.py`, `app_data.py` (filter), `base.py`
   (startup check), the LTI package, `admin/`, `templates/admin_consumer_form.html`, and the `data.py` files
   of `code_queries`, `language_help`, `paper_ideas`, and `tutors`, plus the tests and `test_data.sql`.
   Rename "consumer" in admin URLs, filters, and labels too.
   `reload_consumers()` must load only rows with both an `lti11_key` and a non-blank `lti11_secret`;
   `pylti` would otherwise accept launches signed with an empty secret.
3. Delete `auth_lti` rows in `delete_user_data()`, with a test in `test_privacy.py`.
4. Automatic key creation, and `/lti/jwks.json`, brought over from the Phase 1 branch and switched to the stored key.
5. The shared tool configuration and `/lti/config.json`.
6. Registration form with status, 1.3 fields, the Canvas and Moodle presets, setup values and
   instructions, validation, and the editing/deletion guards.

**Testing the migration:** `tests/test_migrations.py` tests only the migration runner, with throwaway scripts on
a database that already has the *current* schema, so it can't test this. Add a fixture with a frozen copy of the
old tables, migrate it, and compare the result with a new database (ignoring column order, which will differ).
Include blank and `NULL` secrets, and check that existing 1.1 launches still find their classes and
users. These tests can be deleted once the migration has been applied everywhere.

Then rehearse on a copy of each production database, running `PRAGMA foreign_key_check` first.

**Deploying:** the old code can't run on the new schema, even for non-LTI users. Stop the server, back up,
migrate, and start the new code, preferably between terms. If a problem shows up at once, restore the
backup. After that, fix forward, or use a reverse script tested beforehand (and delete the migration's row
from `migrations`, or it won't run again). Once 1.3 accounts exist, reversing loses their logins.

**Done when:** deployed for both apps, with 1.1 launches working as before.

### Phase 3: Launches and accounts

Continues the Phase 1 branch, on top of Phase 2.

1. Replace the configured registrations with DB-backed lookup, and apply the safe-fetch rules to key fetching.
2. Replace the results page with the real launch: roles, required claims, clearing the session, and error messages.
3. The check for launches belonging to another registration, then class lookup, user lookup, and
   account linking.
4. Remove what is left of Phase 1's temporary code, except the dummy picker (Phase 4).

Test setup: Phase 1's harness, which signs ID tokens with a test RSA key and simulates the login redirect and
launch POST, plus a 1.3 registration in `tests/test_data.sql`. Port the 1.1 tests for roles, class
creation and renaming, keeping users separate, and launching after a class was closed (which creates a new
class); keep the 1.1 versions until Phase 6. Put the 1.3 credentials on an existing test registration, as
`test_consumer_admin.py` depends on the number of rows.

Test (some of these are written in Phase 1): unknown issuer or client ID, bad signature, expired token,
missing `exp` or `iat`, state or nonce mismatch, missing, expired, or altered launch cookie, resubmission
after the cookie is cleared (on success and on error), missing claims, institution-only Instructor role,
session cookie attributes inside and outside iframes, cross-site POSTs, and mixed 1.1/1.3 launches (in
either order) reaching the same class and account, with and without the `lti1p1` claim. Also test that a
launch naming another registration's 1.1 key is refused and creates no class, user, or role, but is accepted
once that registration's 1.1 secret is cleared.

**Done when:** launches work end to end on the trial Canvas and Moodle sites.

### Phase 4: Deep linking

1. Replace Phase 1's dummy picker with the real one: picker launch, signed record, and selection submission. The
   signed reply is already written.
2. Saved-link launches, including links created under 1.1, with today's fallback message for links
   that can't be resolved.

Port the existing 1.1 deep-link tests to 1.3. Also test picker submissions with an expired,
altered, or missing record, or one issued to another user or class, and a return URL that isn't HTTPS.

**Done when:** the picker and saved links work on the trial Canvas and Moodle sites.

### Phase 5: Docs and rollout

1. **Contact all five connections early,** before the docs are finished. Find out which are run by a single
   instructor. Today's Canvas docs have instructors install the tool themselves, but 1.3 will
   usually need a Canvas admin, whose review may take months. Give instructors a page to forward: what
   the tool does, what data it receives, and how to set it up. If their school refuses, the fallback is manual
   class creation, with new accounts and a new class.
2. Rewrite the Canvas and Moodle setup docs for both apps, with new screenshots, and update the landing
   pages. Cover:
   - making the tool available, and doing so again for copied courses (if trial item 8 confirms it);
   - testing as a teacher enrolled in the course. Others, including admins, appear as students, and that role
     is kept if they later become instructors, until it is changed in our app;
   - using the picker.
3. Advise schools on timing: making the tool available account-wide affects active courses immediately, so
   doing it between terms is simplest. Otherwise, limit it to chosen courses, if trial item 7 confirms that
   this protects the others.
   A school with several client IDs must make each one available only in the courses that should use its LLM
   key, never account-wide. To consolidate on one client ID, it must first finish its old courses; then we
   clear the other registrations' 1.1 secrets (Decision 2).
4. Review the privacy/DPIA docs for changes in LTI data handling, including the stored LMS user ID, linked
   accounts, and possible second accounts.
5. Pilot with one school, then move the rest, with a planned end date for 1.1.

**Backing out.** A school can return to 1.1 by turning off or removing the 1.3 tool, as long as its 1.1 tool
is still installed. Classes, linked accounts, and saved links keep working. So schools should keep 1.1
installed, and we should keep its secret, until a full term has passed on 1.3. Canvas's blocks on 1.1 will
end this option.

**Done when:** the pilot has run for several weeks with a full class, an instructor has used the picker, an
admin has completed setup from the docs alone, and there are no unexplained duplicate accounts or classes.

### Phase 6: Remove 1.1

Start once no connection has had a 1.1 launch for a full term. Copied courses may keep some going, and Moodle
has no deadline, so contact any that remain.

- Remove `pylti`, `PYLTI_CONFIG`, `reload_consumers()`, the 1.1 launch code, `config.xml`, account
  linking, the check for launches belonging to another registration, the 1.1 picker (including its template,
  `lti_content_select.html`), and the 1.1 tests with their `oauthlib` dependencies.
- Drop `lti11_secret` (its `CHECK` goes with it), then the `lti11_key` index, then `lti11_key` and
  `lti11_last_launch`. No table rebuild is needed.
- Delete the `lti` rows from `auth_external`. They contain email addresses and nothing will use them. Then
  `VACUUM`, to remove them and the old secrets from the file. Anyone who never launched through 1.3 will get a
  new account if they return.
- Keep rows for schools that never moved to 1.3, so their old classes still have an owner.
- Keep `/lti/` working as a link identifier (Decision 5), and replace the 1.1 launch view with a static page
  saying that the link uses a retired version of LTI. It must accept GET (today `/lti/` is POST-only, so
  opening it directly gives a 405 error) and POST (from any remaining 1.1 links). Keep `@allow_cross_origin`
  on it, or those POSTs would get a bare 403 error. This is safe only because the page ignores the request
  and changes nothing; say so in a comment, as the decorator is otherwise for views that authenticate requests.

### Later: Dynamic Registration

Build this if more schools want to connect than manual setup can comfortably handle. See Decision 9 for the
requirements. Test it against a mock LMS, then on Canvas and Moodle.

---

## 5. Verification

- `pytest`, `mypy`, `ruff check --fix`, and `djlint src` after each phase.
- Basic launch and deep linking against the IMS reference tool.
- Before rollout, an end-to-end check on real Canvas and Moodle sites: setup, launch, class and account
  creation, picker, saved link, and the fallback for a broken link.

## 6. Risks

- **The Canvas assumptions are wrong:** tested first, in Phase 1.
- **Canvas's deadlines arrive before schools have moved:** early contact, and targets that leave a term to
  spare.
- **A school's review is slow or refuses the tool:** something to forward early, with manual class creation as
  the fallback.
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
