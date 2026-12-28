Developer Documentation
=======================

This document provides information for developers working on the Gen-Ed
framework and applications built on it.  It covers the project structure,
development environment setup, and contributing guidelines.  For instructions
on how to install and run the applications, see `README.md`.


## Project Structure

The project repository contains several key files and directories at its root level:

- **pyproject.toml:** The central configuration file for the Python project,
  defining metadata, dependencies, and settings for tools like Ruff, mypy,
  djlint, and pytest.
- **instance/:** This directory is configured via the `FLASK_INSTANCE_PATH`
  environment variable (usually set in `.env`). It holds persistent
  runtime-generated files not tracked by Git, primarily the application's
  SQLite database (`[...].db`), but also backups and/or files for domain
  verification (`.well-known/`).
- **src/:** Contains the primary source code for both the Gen-Ed framework and
  the applications built on it.
    - **gened/:** The code for the Gen-Ed framework itself, containing all
      code *shared* by all Gen-Ed applications. This includes functionality
      such as authentication, database management, and LTI integration.
    - **components/:** Self-contained, reusable components providing specific
      features (e.g., code queries, tutors). Each application is built by
      combining a set of these components.
    - **codehelp/, starburst/:** Application packages, each
      containing a Flask/Gen-Ed app factory that assembles and configures a set
      of components from `src/components/` to create a complete application.
    - **[dir]/templates:** Jinja2 templates. Templates in an
      application-specific or component-specific directory often extend base
      templates found in `src/gened/templates`.
    - **[dir]/migrations:** Database migration scripts. Scripts in
      `src/gened/migrations/` apply to the common schema. Component-specific
      migrations are located in subdirectories within
      `src/components/[component_name]/migrations/`, and application-specific
      migrations can be found in `src/[application_name]/migrations/`. All are
      applied using the custom migration command: `flask migrate`.
- **tests/:** Contains unit and integration tests for the Gen-Ed framework and
  the CodeHelp applications.  Most tests are executed on instances of CodeHelp,
  even when testing functionality solely contained in `src/gened/`, and
  Starburst is not tested.
- **dev/:** Includes scripts and tools for development tasks, such as testing
  prompts and evaluating models.

### src/gened/

- **base.py:** Defines the `GenEdAppBuilder` class, which application factories
  in each app's `__init__.py` use to build and configure a Flask app with
  Gen-Ed components.
- **schema_common.sql:** The initial database schema for tables common to all
  Gen-Ed applications. Used when creating a new database with `flask initdb`.

Most other files in the framework provide utility functions and Flask routes
for functionality common to all Gen-Ed applications.  A few of the more
important ones:

- **admin/:** Administrator interfaces.
- **class_config/:** Provides a generic mechanism for components to define and
  manage configuration items on a per-class basis. All items from all
  components are stored in the single common `config_items` table (keyed by
  the component-defined `item_type`), not in per-component tables.
- **lti/:** LTI launches and deep linking. Code specific to one LTI version is in
  its own module (`v11.py`); the other modules are shared by all versions.
- **auth.py:** User session management and authorization, including
  login/logout.  Generally, only the admin users are "local," with credentials
  stored in the database.  For most users, authentication is handled via either
  OpenID Connect (in `oauth.py`) or LTI (in `lti/`).
- **classes.py:** Routes for creating new classes and switching between classes
  (as a student).
- **access.py:** Access controls for routes. Components and their features
  can be enabled/disabled on a per-class basis, and routes can be protected
  accordingly (e.g., `RequireComponent`, `control_blueprint_access`).
- **app_data.py:** Data source definitions used to present component data to
  users, instructors, and admins, plus personal data deletion handlers.
- **db.py:** Database connections and operations. The `flask` CLI commands
  (`initdb`, `newuser`, `setpassword`, `migrate`) are defined in
  `db_admin.py` and `migrate.py` (see `flask --help` for a list of commands).
- **docs.py:** Renders the Markdown pages in an application's `docs/`
  directory as documentation pages on the site.
- **instructor.py:** Instructor-specific routes, including the instructor
  dashboard, student data management, and class data export.
- **llm.py:** Configuring, selecting, and using LLMs. Components should call
  LLMs through this module rather than instantiating LLM API clients directly:
  `get_llm()` selects the model and API key appropriate for the current
  context (a per-class key if one is set, otherwise the system key), and the
  `with_llm(...)` decorator wraps a route's LLM usage, including handling of
  free-query tokens and user-facing errors (e.g., no key available, no tokens
  left).
- **models.py:** LLM model registry and model management routes.

### src/[application]/

A few applications included in the repository.  Each application includes one
or more Gen-Ed components as its core functionality, wrapping them in the
general user- and class-management code provided by Gen-Ed.

- **__init__.py:** Defines the Flask application factory `create_app()`, which
  is the entry point to the application. It instantiates a `GenEdAppBuilder`
  and adds the required components (e.g., `code_queries`, `tutors`) from
  `src/components/` to build the full Flask app.  It also sets configuration
  values specific to the application.
- **schema.sql:** An optional file for the initial schema of any tables unique
  to the application. Most schema definitions are now located within their
  respective components (e.g., `src/components/code_queries/schema.sql`). It is
  used alongside `schema_common.sql` and component schemas when creating a new
  database with `flask initdb`.
- **templates/:** Jinja2 templates -- any that need to be customized
  specifically for the application.  Note that many of these are used by
  routes defined in `src/gened/` -- in those cases, the route's code is
  generic, but some aspect of the page contents are still
  application-specific.
- **docs/:** Markdown pages rendered into the application as documentation
  pages (e.g., privacy policy, LTI setup guides) by `src/gened/docs.py`.

### src/components/[component]/

Each component is a subpackage that encapsulates one piece of functionality
(e.g., a query interface, a tutor) for use in any Gen-Ed application.  Its
`__init__.py` defines and exports `gened_component`, a `GenEdComponent` object
that tells the framework everything it needs to know about the component.  See
`src/gened/components.py` for the available fields.

A component typically also includes some of:
  routes.
- **`schema.sql`**: The database schema for the component's own tables.
- **`data.py`** or similar: Data sources, admin charts, and data deletion
  handlers.
- **`helper.py`** or similar: Core logic, including the Flask Blueprint for its
- **`prompts.py`**: Prompts for use with LLMs.
- **`migrations/`**: Database migration scripts.
- **`templates/`**: Jinja2 templates.

To create a component, add a new directory with this structure, then pass its
`gened_component` to `builder.add_component()` in each application that should
use it (in `src/[application]/__init__.py`).

#### Access Control

Components and their features can be enabled or disabled per class.  All routes
in the component's `blueprint` and its config table's `extra_routes` are
automatically protected with `RequireComponent`, so they are only accessible
when the component is available and enabled.  Protect any other routes, or add
finer per-route controls, using `src/gened/access.py` (e.g., `route_requires`,
`control_blueprint_access`).

A component that is only useful to others (e.g., learning contexts) can set
`enabled_by_dependents`.  Instructors can't toggle it; it is enabled in a class
whenever a component or feature that depends on it is available and enabled.

#### Component Boundaries

These rules keep components independent.  They are enforced by `mypy` and
`tests/test_component_boundaries.py`, except as noted:

- **Imports:** Import from another component's package (e.g.,
  `from components.learning_contexts import ContextConfig`), never from the
  modules inside it.  The `__all__` list in its `__init__.py` is its public
  interface; to share something else, add it there.  This applies to
  applications, too.
- **Dependencies:** A component that imports from another must list that
  component's `name` (not its package name) in `dependencies`, or in
  the `dependencies` of a `ComponentFeature` if only that feature uses it.  An
  application that registers a component without its dependencies will fail at
  startup.
- **Share links:** The component that provides a page registers any share links
  to it (in `share_links`), even for items in another component's config table.
  A component should not refer to the components that depend on it.
- **Direction:** `gened` never imports from components or applications, and
  components never import from applications.
- **Data:** A component's SQL uses only its own tables and those in
  `schema_common.sql`.  If it needs another component's table, reconsider which
  one should own the table, or have the owner export a function that provides
  the data.  *SQL in routes and migrations is not checked automatically.*


## Development

### Setting up the Development Environment; Running an Application

See the instructions in `README.md`.

### Running Tests

First, install development dependencies:

```sh
pip install -e . --group dev
```

Note: the `--group` option requires pip 25.1 or newer.  If your pip is older,
upgrade it first (`pip install --upgrade pip`).

Run all tests:

```sh
pytest
```

The `app` fixture in `tests/conftest.py` builds a CodeHelp application on a
throwaway database in a temporary directory (configured via `.env.test`), so
tests never touch the development database in `instance/`.  LLM calls are
mocked by default via `src/gened/testing/mocks.py`; tests marked with
`use_real_openai` instead make real requests to the OpenAI API.

For a code coverage report (written to `htmlcov/index.html`):

```sh
pytest --cov=src/gened --cov=src/components --cov=src/codehelp --cov-report=html
```

### Type Checking, Code Style, and Standards

The project uses mypy for static type checking (in strict mode), and Ruff and
djLint for linting and style checks.  These are all configured in
`pyproject.toml`.

Run the checks from the project root:
- Type checking: `mypy`
- Python linting: `ruff check`
- Template linting: `djlint -`

All new code should pass these checks. Code should be correctly typed with no
mypy errors (ignoring unavoidable errors from third-party libraries lacking
type information). The project supports Python 3.11–3.14, and CI runs `mypy`
and `pytest` (on Linux and Windows) for every pull request.

### Updates

#### Dependencies

If dependencies in `pyproject.toml` change, your environment may no longer have
the correct libraries installed.  To be sure you have all dependencies
installed, run `pip install -U -e . --group dev` from the project root.

#### Database Schema

If the database schema changes (e.g., due to pulling new code), your development
database (typically stored in `instance/`) will be outdated, and the application
may crash. To update an existing database to the latest schema, use the custom
migration tool provided by Gen-Ed (via the `gened.migrate` module):

```sh
flask migrate
```

Note that the `flask` CLI commands operate on the application named by the
`FLASK_APP` environment variable (usually set in `.env`, e.g.,
`FLASK_APP=codehelp`).  To run any of them against a different application in
this repository, override it explicitly: `flask --app starburst migrate`.

This command finds and applies any pending migration scripts located in
`src/gened/migrations/`, `src/[application_name]/migrations/`, and in any of
the application's component directories (`src/components/[component_name]/migrations/`).
Typically, typing `A` at the prompt to apply all new migrations will bring your
database schema up to date (`flask migrate --auto` does the same
non-interactively). A timestamped backup of the database is automatically
saved to `instance/backups/` before any migrations are applied. Note that this
command modifies an *existing* database; use `flask initdb` only when creating
a *new* database from scratch.

To *create* a new migration, add a new `.sql` script to the appropriate
`migrations/` directory (framework-wide changes go in
`src/gened/migrations/`; otherwise use the application's or a component's
directory).  Name it `YYYYMMDD--description.sql`: scripts are applied in
filename order across *all* of these directories, and duplicate filenames are
an error, so the date prefix keeps new migrations ordered after existing ones.

### Contributing

Contributions to the project are welcome!  Please follow these steps:

1. Fork the repository.
2. Create a new branch for your feature or bug fix.
3. Make your changes and commit them to the branch with descriptive messages.
4. Run `mypy` to check for type errors in the new code.  Correct any you find.
5. Run `pytest` to run tests.  Ensure they all pass.
6. Push your changes to your fork.
7. If the main repository has changed since you made your branch, please
   merge the new main into your branch *or* rebase onto the latest commit.
8. Submit a pull request to the main repository.
9. In the pull request, you will be asked to sign the CLA found in
   `contributors/contributor_license_agreement.md`.

