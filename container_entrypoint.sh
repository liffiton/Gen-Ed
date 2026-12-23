#!/bin/sh
# Entrypoint script for use in containers

set -e   # fail/exit on any command error

# Report a failure that a restart won't fix, and exit with a distinct status
# (EX_CONFIG from sysexits.h) so systemd can avoid restarting (see CONTAINER.md).
die() {
    echo "$1" >&2
    exit 78
}

# These can be set as env vars on the container; otherwise, we'll use these defaults.
THREADS="${THREADS:-10}"
CONNECTION_LIMIT="${CONNECTION_LIMIT:-100}"

[ -n "$FLASK_APP" ] || die "FLASK_APP must be set (usually in .env)"
[ -n "$FLASK_INSTANCE_PATH" ] || die "FLASK_INSTANCE_PATH must be set (usually in .env)"

# Initialize db on first run
init_db_if_needed() {
    if [ ! -f "${FLASK_INSTANCE_PATH}/.initialized" ]; then
        echo "First run: initializing database..."
        flask initdb || die "Database initialization failed."
        touch "${FLASK_INSTANCE_PATH}/.initialized"
    fi
}

case "$1" in
    serve)
        init_db_if_needed
        # apply migrations
        echo "Applying migrations..."
        flask migrate --auto || die "Migration failed; not starting server."
        # launch server
        echo "Starting server..."
        # Waitress deletes X-Forwarded-* headers by default.  Keep them, so the app can use
        # them if FLASK_APP_BEHIND_PROXY is set (see "Reverse Proxy" in CONTAINER.md).
        exec waitress-serve --listen 0.0.0.0:8080 --no-clear-untrusted-proxy-headers --threads $THREADS --connection-limit $CONNECTION_LIMIT --call "${FLASK_APP}:create_app"
        ;;
    flask)
        # manual "flask cmd"; most need a database
        init_db_if_needed
        exec "$@"
        ;;
    *)
        # pass through anything else without touching the database, so a shell
        # is available for recovery even if initialization fails
        exec "$@"
        ;;
esac
