# LTI Deep Linking — Current State and Completion Plan

Status: **done** — all four work items are implemented. Work items 1 and 2
are committed (`32f0841`, `c823bd5`); work item 3 (deep-link launch handling
in `lti_login`) and work item 4 (launch tests) are implemented in the
working tree, uncommitted. See "Plan to finish" below.

Related TODO items:

- `TODO.txt:4` — `[important] LTI deep linking`
- `TODO.txt:29` (under `Chats:`) — `LTI deep linking to let instructors link in via LTI directly?  [in progress]`
- `TODO.txt:83` — `LTI: Migrate to 1.3` (separate, larger effort; not part of this WIP)

## 1. Background

Gen-Ed uses **LTI 1.0/1.1** (via the `pylti` package,
`pylti@git+https://github.com/liffiton/pylti` in `pyproject.toml`) with Canvas
as the primary LMS.

LTI deep linking (LTI Content Item Selection) lets an instructor, from inside
the LMS editor (e.g., adding a page/assignment in Canvas), launch the app in a
dialog, pick one or more resources, and save them as content items. When a
student later clicks a saved item, the LMS performs a normal
`basic-lti-launch-request` against the URL stored in the content item — which
must identify *which* resource to open.

The intended resources are the app's shareable config items (focused tutors,
contexts), which already have `ConfigShareLink` definitions (see §3.3).

## 2. Current state

### 2.1 Committed work

| Commit | Date | Changes |
|---|---|---|
| `9c35a77` First steps toward LTI deep linking. | 2025-09-12 | Canvas `editor_button` added to `lti_config.xml`; `lti_login` reads `lti_message_type` from session and rejects non-instructors for `ContentItemSelectionRequest` (`src/gened/lti.py:91-99`). **Also contains an unrelated change:** the `TimingConnection` debug toggle was commented out in `src/gened/db.py:63`. |
| `64062f9` Further steps toward LTI deep linking. | 2025-09-12 | New `/lti_content_select` instructor route (`src/gened/class_config/base.py:314-317`); `content_item_return_url` sanity check + redirect to that page (`src/gened/lti.py:96-99,140-146`); first (later replaced) SameSite-for-iframe handling in `src/gened/base.py`. |
| `5da0d02` Add template for WIP LTI deep linking. | 2025-09-20 | Placeholder `src/gened/templates/lti_content_select.html` (see §2.3). |
| `35a91be` fix: more robust, thread-safe way to set SameSite cookie policy. | 2026-05-16 | Replaced the `before_request` SameSite approach with `GenEdSessionInterface` (`src/gened/base.py:65-74`, wired up at `src/gened/base.py:119`): returns `SameSite=None` when `Sec-Fetch-Dest: iframe` (required for the LMS to embed the selection dialog) and `Lax` (or app config) otherwise. |
| `32f0841` Add stable key to ConfigShareLink for LTI deep linking. | 2026-09-05 | `ConfigShareLink.key` field added as first field (`kw_only=True`, documented; `src/gened/class_config/types.py:76-89`); all three call sites converted to keyword args with keys `focused_tutor_chat`, `context_help_form`, `context_inquiry_chat`; share-link key validation (format `[a-z0-9_]+`, globally unique) at component registration (`src/gened/component_registry.py:54-73`); `get_share_link_by_key()` helper (`src/gened/component_registry.py:92-104`); tests in `tests/test_class_config.py`. |
| `c823bd5` feat (wip): implement item-selector for LTI deep linking. | 2026-09-06 | Work item 2: rebuilt `lti_content_select` as a single-select, single-step, standalone dialog page with server-built per-option `content_items` payloads (replacing the stub template); dropped the `content_item_return_url` query arg from the selection redirect (the page reads it from the session); selection-flow tests in `tests/test_lti.py`. |

### 2.2 What works today (end-to-end, verified in code)

```
Instructor clicks editor button in Canvas
  -> Canvas launches /lti/ with lti_message_type=ContentItemSelectionRequest
     (plus content_item_return_url; pylti verifies OAuth and copies all
      LTI_PROPERTY_LIST params, incl. content_item_return_url, into the session)
  -> lti_login (src/gened/lti.py:108):
     - OAuth verified by @lti_flask; lti_authenticated set
     - sanity checks: authenticated, user_id/consumer/context_id/class_name,
       name/email (src/gened/lti.py:121-135)
     - role normalized to instructor|student (src/gened/lti.py:137-143)
     - ContentItemSelectionRequest: instructor-only (else 400),
       content_item_return_url must be in session (else 400)
       (src/gened/lti.py:146-154)
     - consumer/class/user/role created or looked up (src/gened/lti.py:156-187)
      - instructor + selection request -> 302 to
        class_config.base.lti_content_select (no query args; the page reads
        the return URL from the session; src/gened/lti.py:207-211)
    -> /instructor/config/lti_content_select renders the selection page:
       one radio per (item x share-link) pair, each carrying its pre-built
       content_items JSON payload in a data-ci attribute
       (src/gened/class_config/base.py, lti_content_select)
    -> the page's single form POSTs the selected payload directly to the LMS
       return URL (ContentItemSelection)

  [later, a student or instructor clicks the saved content item]
  -> the LMS re-launches the stored URL
     /lti/?dl_table=...&dl_link=...&content_id=... (a normal
     basic-lti-launch-request; the query string is not part of the OAuth
     signature, by design — see work item 3's security note)
  -> lti_login deep-link branch (src/gened/lti.py:193-204):
     - _resolve_deep_link (src/gened/lti.py:55-100) resolves the table and
       share link, verifies the pair matches, re-checks table + link access,
       and looks the item up scoped to the launched class (available date
       not checked)
     - success -> 302 to link.render_url({'name': item.name}), e.g.
       /tutor/new/1?ctx_name=default or /help/?class_id=1&ctx_name=default
     - any failure -> warning flash, then fall through to the role's normal
       redirect (instructor -> config form, student -> default login page)
  ```

### 2.3 What is placeholder / not yet implemented

Nothing — all work items are implemented (3 and 4 uncommitted):

1. ~~**`src/gened/templates/lti_content_select.html` is a stub.**~~
   **Resolved by work item 2** (committed, `c823bd5`): the page now lists
   every access-eligible (item, share-link) pair as a radio option with a
   server-built `content_items` payload (items not yet available are included,
   with a note), and posts the selection directly to the LMS. See work item 2
   below.
2. ~~**Deep-link launch handling is missing.**~~
   **Resolved by work item 3** (implemented, uncommitted): `lti_login` now
   handles `dl_table`/`dl_link`/`content_id` query args via
   `_resolve_deep_link()` (`src/gened/lti.py:55-100`) — a successful launch
   302s into the resource; a failed one flashes a warning and falls back to
   the role's normal landing page. See work item 3 below.
3. ~~**No deep-link *launch* tests.**~~
   **Resolved by work item 4** (implemented, uncommitted): launch tests cover
   every share link for student and instructor, not-yet-available items, and
   all failure modes (unknown table/link, non-integer `content_id`, mismatched
   table/link pair, disabled table or link feature, missing item). See work
   item 4 below.

### 2.4 Tests

`tests/test_lti.py` (29 tests) covers: LTI auth failures (bad/unknown
consumer, wrong secret), auth success redirects per role, class name change,
instructor/student role behavior, `lti_config.xml` availability, the
content-item-selection flow (work item 2: selection-request redirect, the
rendered option list and each option's `content_items` payload, the empty
state, the missing-return-URL redirect, the invalid (non-http(s)) return-URL
rejection, the student selection rejection (400), and the missing-return-URL
launch rejection (400)), and the deep-link launch flow (work items 3-4:
successful launches of all three share links as student and instructor, a
not-yet-available item being served, and unresolvable launches — unknown
table/link, non-integer `content_id`, mismatched table/link, disabled table or
link feature, missing item — falling back to the role's landing page with a
warning flash). Test app
is `codehelp` (conftest.py:58), which registers all of `learning_contexts`,
`code_queries`, and `tutors`. LTI test class is class 1
(`classes_lti` row, test_data.sql:33-35), which already has one config item:
context `id=1, name='default'` (test_data.sql:24).

## 3. Existing infrastructure the implementation reuses

### 3.1 Share links (the complete inventory)

`ConfigShareLink` (`src/gened/class_config/types.py:76-99`) declares, per
config item type, a stable slug (`key`, types.py:85), the label, target
endpoint, and which args to fill in (`class_id` always;
`ctx_name`/`tutor_name` = the item name). Keys are validated at component
registration (format `[a-z0-9_]+`, globally unique;
`component_registry.py:54-73`) and resolvable via `get_share_link_by_key()`
(`component_registry.py:92`).
`render_url()` (types.py:91-99) builds an external URL via `url_for` using
the authenticated class.

Only two config tables declare share links:

| Table (`item_type`) | Component | Key | Label | Endpoint | Args | Gating |
|---|---|---|---|---|---|---|
| `guided_tutor` | tutors | `focused_tutor_chat` | `Focused tutor chat` | `tutors.new_chat_form` | `class_id`, `tutor_name` | `RequireComponent('tutors', feature='guided')` (table) |
| `context` | learning_contexts | `context_help_form` | `Help form` | `helper.help_form` | `class_id`, `ctx_name` | `RequireComponent('code_queries')` (link) |
| `context` | learning_contexts | `context_inquiry_chat` | `Inquiry chat` | `tutors.new_chat_form` | `class_id`, `ctx_name` | `RequireComponent('tutors', feature='inquiry')` (link) |

Definitions: `src/components/tutors/data.py:37-42`,
`src/components/learning_contexts/config_table.py:31-44`.

Component features default to **enabled** when there is no `class_components`
row for the class (`src/gened/components.py:111-122`), so in the LTI test
class all three links pass access checks.

### 3.2 Target routes already accept the needed params

- `tutors.new_chat_form` (`src/components/tutors/chat.py`): route
  `/tutor/new/<int:class_id>`; reads `tutor_name` / `ctx_name` from the
  request args.
- `helper.help_form` (`src/components/code_queries/helper.py:52`): accepts
  `class_id` and `ctx_name`.

### 3.3 Enumeration + access-gating pattern

The class config page already iterates shareable tables/links exactly the way
the deep-link selector must:

- `src/gened/class_config/base.py:152-164` — for each
  `get_registered_components()`, skip components without `config_table`,
  skip if `check_access(*config_table.availability_requirements)` fails.
- `src/gened/class_config/base.py:105-111` — per share link,
  `check_access(*share_link.extra_requirements)` before using it.
- `get_component_config_table_by_name()`
  (`src/gened/component_registry.py:84`) and `get_share_link_by_key()`
  (component_registry.py:92) resolve a table / share link by name / key
  (needed for launch-time resolution).

## 4. Plan to finish

Scope decisions (confirmed): **all** content types with share links are
deep-linkable; the selection dialog is **single-select** and **single-step**
(one form that submits directly to the LMS — no confirm screen); the page is
a standalone, compact document sized for the LMS dialog iframe (no app
layout/navbar).

### Work item 1 — `ConfigShareLink.key` — **done** (`32f0841`)

A stable slug field `key: str` was added as the first field of
`ConfigShareLink` (`kw_only=True`, with a doc comment) so a deep-link URL
can name a *specific* link — necessary because a `context` item maps to two
links (Help form vs Inquiry chat) that share the `ctx_name` arg shape, so
`ctx_name` alone is ambiguous at launch time. All three call sites were
converted to keyword args:

- `focused_tutor_chat` (tutors/data.py:38)
- `context_help_form` (learning_contexts/config_table.py:32)
- `context_inquiry_chat` (learning_contexts/config_table.py:39)

Also implemented beyond the original sketch:

- Registration-time validation in `register_component()`
  (`component_registry.py:44-51`) via `_check_share_link_keys()`
  (component_registry.py:54-73): keys must match `[a-z0-9_]+` and be
  globally unique across components.
- `get_share_link_by_key()` helper (component_registry.py:92-104) for
  launch-time resolution in work item 3.
- Tests in `tests/test_class_config.py` (invalid format rejected, duplicate
  key rejected, lookup resolves / misses).

### Work item 2 — Rebuild the content selection page (single-select, single-step) — **done**

Files: `src/gened/class_config/base.py` (`lti_content_select`),
`src/gened/templates/lti_content_select.html`

**Implementation note (one deviation from the sketch):** the sketch wrote each
radio's payload as `data-ci="{{ option.content_items | tojson }}"`. `tojson`
marks its output as safe `Markup` (bypassing auto-escaping) and, since
`content_items` is a JSON *string*, it emits a JSON string literal whose
unescaped `"` delimiters break the HTML attribute (the browser reads
`data-ci=""`). Instead the template renders
`data-ci="{{ option.content_items }}"` and lets Jinja's auto-escaping escape it
into a valid attribute; the browser decodes it back to the original JSON
document, so the inline script copies the attribute value straight into the
hidden `content_items` input (no `JSON.parse`). `json.dumps(..., indent=2)`
server-side still guarantees the JSON is valid and item names are safely
escaped. The `lti.py` query-arg cleanup (below) was done as part of this item.
Four tests were added to `tests/test_lti.py` (see work item 4).

The page renders in a small dialog **inside the LMS** (Canvas iframe), so it
is a standalone, compact document — it does *not* extend `base.html`
(no navbar/footer/AlpineJS). The placeholder's missing `{% extends %}` is
correct for this context and stays that way.

**Route (GET only)** — build the option list *and* pre-build the LTI response
for every option. There is no POST to our app: the page's single form posts
directly to the LMS.

- Return URL comes from the session —
   `session['content_item_return_url']` (pylti populated it from the
   OAuth-verified launch; its presence is already enforced at lti.py:151-154),
  **not** from a query arg. If it is missing (instructor navigated to the page
  directly), or is not an absolute http(s) URL (required by the LTI spec; the
  check stops a registered LMS from controlling the form's action, e.g. with a
  `javascript:` URL), flash a warning and redirect to `config_form`.
- Iterate registered components' config tables, access-gated exactly like
  `config_form` (base.py:152-164); per share link,
  `check_access(*share_link.extra_requirements)` (base.py:107).
- Items per table via `table.get_items()` (types.py:117) — **all** items,
  including those whose `available` date is in the future. (Decided: instructors
  should be able to deep-link an item before it is marked available; a launch to
  such an item is *allowed*, not gated — see work item 3.)
- Each option — one per item+link pair, so a `context` item appears under both
  its links — carries:
  - a value `"{table_name}:{link.key}:{item.row_id}"` (unambiguous: keys match
    `[a-z0-9_]+`, id is an int),
  - a display label `"{item.name} — {link.label}"`, grouped by table under
    `table.display_name`; for an item not yet available, a note is appended —
    `"(not yet available; available {available_date})"` — so the instructor is
    not surprised that a link to it works before that date. The `available`
    date is read from `config_items` (same UTC+12 threshold as
    `get_items(available_only=True)`), since it is not carried on the item
    object,
  - a pre-built `content_items` JSON string, serialized with
    `json.dumps(..., indent=2)` (guaranteed-valid JSON, safe escaping of item
    names) — never hand-written in the template:
    - `@id`: `gened_{table_name}_{item_id}_{link.key}` — includes the link key
      because a `context` item maps to two links; without it, both would get
      the same `@id` in LMS-stored items (the LTI spec intends `@id` to be a
      unique identifier; deviation from the original sketch — see §6)
    - `text`: `"{APPLICATION_TITLE}: {link.label} – {item.name}"`
    - `url`: `url_for('lti.lti_login', _external=True, dl_table={table_name},
      dl_link={link.key}, content_id={item_id})`
    - `mediaType`: `application/vnd.ims.lti.v1.ltilink`
    - `placementAdvice`: `presentationDocumentTarget: window` (opens in a new
      tab, appropriate for chat/help UIs)
- If there are no options, show a "nothing to link yet" message instead of a
  form.

**Template** — one form whose action is the return URL:

- Hidden inputs `lti_message_type=ContentItemSelection`,
  `lti_version=LTI-1p0`, and `content_items` (initially empty).
- Radio buttons grouped by table in `<fieldset>`/`<legend>`; each radio
  carries its option's pre-built JSON in a
  `data-ci="{{ option.content_items | tojson }}"` attribute.
- A small inline script fills the hidden `content_items` input from the
  selected radio's `data-ci` on submit — exactly one `content_items` field,
  holding the selected option's payload. `<noscript>` note otherwise.
- Keep the SPDX header comment (AGENTS.md).

**Why single-step (was two-step):** the final form posts directly to the LMS —
 that POST *is* the save operation and cannot be validated or redone on our
 side, which is why the original plan added a confirm screen. Since every
 option is access-checked server-side at render time (and not-yet-available
 items are labeled as such), the option label already states exactly what will
 be linked, and a saved item remains
editable/removable in the LMS, the confirm screen bought little for an extra
click — so it was dropped (see §6).

**Optional cleanup — done:** the redirect at lti.py:140-143 previously passed
`content_item_return_url` as a query arg that the page no longer reads; that
query arg was dropped (the page reads the return URL from the session).

**Security notes:** there is no POST to our app in this flow at all; the only
POST is browser-initiated to the LMS's return URL (session-stored,
OAuth-verified at launch — no open-redirect surface). The return URL is also
validated to be an absolute http(s) URL before being rendered into the form
action, so a misconfigured or malicious registered LMS cannot inject a
non-http(s) action (e.g. `javascript:`) that would execute in the app's origin.
Every option is
access-checked server-side at render time, and the target endpoint comes from
the registered `ConfigShareLink` definition, never from the request. (Items not
yet available are *also* offered, by design — see work item 3.) SameSite for
the in-iframe GET is already handled by `GenEdSessionInterface` (base.py:65-74).

### Work item 3 — Handle deep-link launches in `lti_login` — **done** (uncommitted)

Implemented as a `_resolve_deep_link()` helper (`src/gened/lti.py:55-100`)
plus a deep-link branch in `lti_login` (`src/gened/lti.py:193-204`), inserted
after `set_session_auth_user/class` (lines 190-191), before the role-based
redirect (lines 206-215) — as sketched below.

**Deviations from the sketch (all deliberate):**

- **Item lookup uses `table.get_item_by_id()`** (types.py:168-185) rather
  than raw SQL. It performs the same class-scoped lookup the sketch
  specified (`WHERE id=? AND class_id=? AND item_type=?`) via the
  authenticated class set at lti.py:191, so the launch stays scoped to the
  launched class.
- **The table's availability requirements are also checked**
  (`check_access(*table.availability_requirements)`) in addition to the
  link's `extra_requirements`, so a deep link to a whole disabled component
  (e.g. `tutors:guided`) falls back instead of reaching a broken target.
- **Cross-table consistency check:** share-link keys are globally unique, so
  a valid `dl_link` could name a link that does not belong to the named
  `dl_table` (e.g. `dl_table=context&dl_link=focused_tutor_chat`); the
  resolver rejects any pair that is not a registered (table, share-link)
  combination.
- **Failure flashes a warning** — "The linked content could not be opened. It
  may have been deleted from this class, or a feature that provides it may be
  disabled." — in addition to the logged warning, then falls through to the
  role's normal redirect. The sketch's silent fall-through would have left
  users wondering why their click opened an unrelated page.
- **Non-integer `content_id`** is rejected explicitly (the sketch left it
  implicit).

Sketch (what was planned):

- If the launch URL carries `dl_table`, `dl_link`, and `content_id` query
  args:
  1. Resolve the table with `get_component_config_table_by_name(dl_table)`.
   2. Find the share link by `key` (`get_share_link_by_key()`); re-check
      `check_access(*link.extra_requirements)`.
   3. Look up the item **scoped to the launched class**:
      `SELECT * FROM config_items WHERE id=? AND class_id=? AND item_type=?`.
      **Do not** filter by the `available` date: launching a deep link to an
      item that is not yet marked available is intentionally allowed (decided
      with the work item 2 selector change), so a not-yet-available item is
      served, not gated.
    4. On success: `redirect(link.render_url({'name': item_name}))` —
       `render_url` uses the authenticated class (set at lti.py:191) and the
       item name, producing e.g.
      `/tutor/new/1?tutor_name=...` or `/help/?class_id=1&ctx_name=...`.
   5. Any miss (unknown table/link, bad id, access denied): log a warning and
      fall through to the existing instructor/student redirects.
- This applies to both roles: an instructor launching their own deep link also
  lands on the content, not the config form.
- **Not-yet-available items:** allowed through (see step 3). The target routes
  already behave this way for a named item — `get_item_by_name`/
  `get_item_by_id` (types.py:149+) resolve an item without checking
  availability — so no extra gating is introduced; the `available` date only
  affects the *listings* (student dropdowns), not a direct/named launch.

**Security note:** the launch URL's query args are *not* covered by the OAuth
signature (pylti verifies the POST form body; the signature base uses
`base_url`, which excludes the query string). This is acceptable because the
args are only ever used to pick among items that exist in the *launched*
class — worst case, a user lands on a valid resource of their own class.
There is no cross-class access and no arbitrary-endpoint injection: the
target endpoint comes from the registered `ConfigShareLink` definition, never
from the request.

**Contingency (verify against a real Canvas test instance; setup docs in
`media/docs/`):** per the LTI Content Item spec, the LMS passes the stored
URL's query params back at launch, and Canvas generally complies — but this
should be confirmed once with a live test. If an LMS strips the query string,
move the identifiers into a path-encoded route (e.g.
`/lti/launch/<table>/<link_key>/<item_id>`) using the same `@lti_flask`
decorator; the rest of the design is unchanged.

### Work item 4 — Tests — **done** (uncommitted)

File: `tests/test_lti.py`

- `LTIConsumer.generate_launch_request()` (tests/test_lti.py:35) now accepts
  `message_type` (default `basic-lti-launch-request`), `context_id`,
  `return_url` (work item 2), and — new — `query`: appended to the launch URL
  **after** signing, mirroring an LMS posting to the stored deep-link URL.
  pylti verifies the form body against the base URL, which excludes the query
  string, so the args are not covered by the OAuth signature (the same
  property work item 3's security note relies on).
- `_assert_deep_link_item()` (tests/test_lti.py:256) asserts a deep-link
  option's payload `@id`/`url`/`text`; `test_lti_content_select_page` was
  refactored onto it.

Tests added by work item 2 (all passing; committed in `c823bd5`):

1. ✅ Instructor `ContentItemSelectionRequest` launch → 302 to
   `class_config.base.lti_content_select` (no query args).
2. ✅ GET the select page (instructor session) → 200; a single form whose
   action is the return URL; lists every access-eligible (item, link) pair —
   now including an inserted `guided_tutor` (7 radio options; this closes the
   sketch's "extend test 3" item).
3. ✅ Each option's embedded `content_items` payload (the per-radio `data-ci`
   attribute) parses as JSON with the expected `@id`, `text`, and
   `dl_table`/`dl_link`/`content_id` URL.

Also added by work item 2 (not in the original sketch): the empty state (no
items → "nothing to link yet", no form), the missing-return-URL redirect to
`config_form`, the invalid (non-http(s)) return-URL rejection (value
discarded, warning shown on `config_form`), the student
`ContentItemSelectionRequest` rejection (400, lti.py:146-150), and the
instructor selection request without `content_item_return_url` (400,
lti.py:151-154).

Launch tests added by work items 3-4 (all passing):

4. ✅ `test_lti_deep_link_student_inquiry_chat` (test_lti.py:430) — student
   launch of `?dl_table=context&dl_link=context_inquiry_chat&content_id=1` →
   302 to `tutors.new_chat_form` (`class_id=1`, `ctx_name=default`);
   following the redirect → 200.
5. ✅ `test_lti_deep_link_instructor` (test_lti.py:447) — an instructor
   launching their own deep link lands on the content, not the config form.
6. ✅ `test_lti_deep_link_help_form` (test_lti.py:463) — student launch of
   `context_help_form` → 302 to `helper.help_form`; following → 200.
7. ✅ `test_lti_deep_link_guided_tutor` (test_lti.py:478) — student launch of
   an inserted focused tutor → 302 to `tutors.new_chat_form`
   (`tutor_name=tutor1`); following → 200 showing the Guided Chat.
8. ✅ `test_lti_deep_link_not_yet_available` (test_lti.py:502) — an item whose
   `available` date is in the future is still served, not gated.
9. ✅ `test_lti_deep_link_miss_falls_back_with_flash` (test_lti.py:528,
   parametrized Student/Instructor) — unknown `content_id` → 302 to the
   role's landing page (`DEFAULT_LOGIN_ENDPOINT` / `config_form`) with the
   warning flash rendered on that page.
10. ✅ `test_lti_deep_link_bad_args` (test_lti.py:560, parametrized) —
    unknown `dl_link`, unknown `dl_table`, non-integer `content_id`, and a
    `dl_link` that does not belong to the named `dl_table` all fall back with
    the warning flash.
11. ✅ `test_lti_deep_link_table_unavailable` (test_lti.py:574) —
    `tutors:guided` disabled for the class → falls back even though the link
    itself has no extra requirements.
12. ✅ `test_lti_deep_link_link_access_denied` (test_lti.py:603) —
    `tutors:inquiry` disabled for the class → falls back.

## 5. Verification

Per `AGENTS.md` — run 2026-09-06 against the current diff:

- `pytest` (full suite; uses `pytest-xdist -n auto`) — **208 passed**
- `pytest tests/test_lti.py` (focused) — **29 passed**
- `mypy` (strict) — clean
- `ruff check` — only pre-existing warnings (incl. `lti_login` complexity in
  `src/gened/lti.py`, accepted)
- `djlint src` — clean

Remaining: one manual end-to-end check against a test Canvas instance
(register the app, use the editor button, select and save an item, launch it
as a student) to confirm the LMS passes the query params back (see the
contingency note in work item 3).

## 6. Open items (proposed defaults)

- ~~**`@id` format:**~~ **Confirmed** — work item 2 (implemented) uses
  `gened_{table_name}_{item_id}_{link.key}` rather than the originally sketched
  `gened_{table_name}_{item_id}`, because a `context` item is linkable under two
  links and both would otherwise get the same `@id` in LMS-stored content items
  (the LTI spec intends `@id` to be a unique identifier).

## 7. Reference files

| File | Relevance |
|---|---|
| `src/gened/lti.py` | LTI launch handler (`lti_login`, lines 108-215); selection-request checks (lines 146-154); `_resolve_deep_link` (lines 55-100); deep-link launch branch (lines 193-204); selection redirect (lines 207-211, no query args); role fallbacks (lines 206-215) |
| `src/gened/templates/lti_config.xml` | Canvas extension; `editor_button` with `ContentItemSelectionRequest` (lines 21-27) |
| `src/gened/class_config/base.py` | `lti_content_select` route (lines 317-367, work item 2); enumeration pattern (lines 105-111, 152-164) |
| `src/gened/templates/lti_content_select.html` | Selection page (work item 2) — standalone, no `base.html` extends, since it renders in the LMS dialog iframe |
| `src/gened/base.py` | `GenEdSessionInterface` SameSite handling (lines 65-74, 119) |
| `src/gened/class_config/types.py` | `ConfigShareLink` (lines 76-99; `key` at 85), `ConfigTable` (line 102+) |
| `src/gened/component_registry.py` | share-link key validation (lines 54-73), `get_component_config_table_by_name` (line 84), `get_share_link_by_key` (line 92), `get_registered_components` (line 107) |
| `src/gened/components.py` | Component feature enablement logic (lines 90-122) |
| `src/gened/db.py` | `TimingConnection` comment-out (line 63) - included but unrelated |
| `src/components/tutors/data.py` | `guided_tutor_config_table` + share link (lines 29-46) |
| `src/components/learning_contexts/config_table.py` | `contexts_config_table` + two share links (lines 23-46) |
| `src/components/tutors/chat.py` | `tutors.new_chat_form` target route (accepts `tutor_name`/`ctx_name`) |
| `src/components/code_queries/helper.py` | `helper.help_form` target route (line 52) |
| `tests/test_lti.py` | LTI tests incl. selection + deep-link launch flows; `LTIConsumer` helper (lines 29-81; `generate_launch_request` takes a `query` arg, line 35); launch tests (lines 430-624) |
| `tests/test_class_config.py` | Share-link key validation + lookup tests (work item 1) |
| `tests/test_data.sql` | LTI consumer (line 5), class 1 + context item (lines 24, 33-35) |
| `TODO.txt` | Items 4, 29 (this WIP), 83 (LTI 1.3 migration) |
