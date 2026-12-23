# Container Deployment

This project can be deployed in a container using Podman or Docker. The instructions below focus on running the **CodeHelp** application, but any Gen-Ed application (such as Starburst) can be run by setting `FLASK_APP` accordingly.

The instructions below are for rootless Podman and use `podman` in examples, but `docker` can be used as a drop-in replacement for almost all commands.

## Build the Image

From the project root:

```bash
podman build -t gen-ed .
```

## Prerequisites

Before running the container, prepare the following:

1. **`.env` file** — Create a `.env` file with the required environment variables. See `README.md` for the full list. The container entrypoint specifically requires `FLASK_APP` and `FLASK_INSTANCE_PATH`, and the application requires others.

2. **Instance directory** — Create a directory to hold the database and other persistent files. You'll mount this inside the container at a path of your choice, then set `FLASK_INSTANCE_PATH` in `.env` to that same path. We recommend `/var/instance` as the mount-point path in the container.

   Optionally, create a `.well-known` folder inside your instance directory and place any `/.well-known` files here (e.g. for domain verification).

## Test via CLI

Run the container to verify it starts correctly:

```bash
podman run --rm \
    --env-file .env \
    -v ./instance:/var/instance:Z \
    -p 127.0.0.1:8080:8080 \
    gen-ed
```

> The `:Z` flag handles SELinux relabeling on Fedora/RHEL; on other systems, it is unneeded but harmless.

On first run, the container will initialize the database. On every run, it applies any pending migrations before starting the server. You should be able to reach the application at http://127.0.0.1:8080/ in your browser.

## Administration

If the application is not already running, create an admin user by passing a Flask command through the entrypoint:

```bash
podman run --rm \
    --env-file .env \
    -v ./instance:/var/instance:Z \
    gen-ed flask newuser --admin username
```

The entrypoint handles environment validation and database initialization, then executes the `flask` command. A generated password will be printed to the terminal.

If the application is already running, run the command inside its container instead. (On SELinux systems, starting a second container with the `:Z` volume flag can cut off the running container's access to the instance directory.) For the systemd service described below:

```bash
podman exec systemd-codehelp flask newuser --admin username
```

Other flask commands can be executed in a similar way.  See `README.md` and the output of `flask --help` for more.

## Run in Production with a Systemd Quadlet

Quadlets are the recommended way to manage Podman containers with systemd. These instructions create a rootless user-level service.

> You'll also want a reverse proxy to handle HTTPS. See [Reverse Proxy](#reverse-proxy) below.

### Create the Unit File

We will create a systemd container service to launch and manage the
application.  For a few simple (optional) layers of security, we'll set it to
mount container filesystems read-only, and we'll run the application inside the
container with an unprivileged user.

Create `~/.config/containers/systemd/codehelp.container`:

```ini
[Unit]
Description=CodeHelp Container
After=network-online.target
# give up if the service repeatedly fails to start
StartLimitIntervalSec=300
StartLimitBurst=5

[Container]
Image=localhost/gen-ed
EnvironmentFile=/absolute/path/to/.env
Volume=/absolute/path/to/instance:/var/instance:Z
PublishPort=127.0.0.1:8080:8080
# security: mount container filesystems read-only
ReadOnly=True
# security: run as unprivileged user (nobody) inside container
User=65534
# map uids so 'nobody' user can read/write mounted instance data
UserNS=keep-id:uid=65534,gid=65534

[Service]
Restart=on-failure
RestartSec=5
# don't retry setup failures (see "Work in the Container" below)
RestartPreventExitStatus=78

[Install]
WantedBy=default.target
```

Update the `EnvironmentFile` and `Volume` paths to match your actual `.env` and instance directory locations. The container-side path in `Volume` must match the `FLASK_INSTANCE_PATH` value in your `.env` file.

### Enable User Linger

This allows the user-level service to run on boot rather than only on user login:

```bash
sudo loginctl enable-linger $USER
```

### Manage the Service

The service and container are named after the unit file: `codehelp.container` creates `codehelp.service`, which runs a container named `systemd-codehelp`.

```bash
# Reload systemd to recognize the new quadlet
systemctl --user daemon-reload

# Start the service
systemctl --user start codehelp

# Check status
systemctl --user status codehelp
```

### Updating

To deploy a new version, rebuild the image and restart the service:

```bash
podman build -t gen-ed .
systemctl --user restart codehelp
systemctl --user status codehelp
```

### Work in the Container

To run commands inside the running container (usually not necessary), launch an interactive shell in it:

```bash
podman exec -it systemd-codehelp /bin/bash
```

Flask commands like `flask --help` should work in that shell.

If `FLASK_APP` or `FLASK_INSTANCE_PATH` is missing, or if database initialization or a migration fails, the container exits with status 78, and the service stays stopped rather than restarting. For other failures (e.g., a missing `SECRET_KEY`), systemd retries a few times before giving up. Once the problem is fixed, start the service again:

```bash
# Clear the failure count, in case systemd hit its restart limit
systemctl --user reset-failed codehelp
systemctl --user start codehelp
```

If the container won't stay running (after a failed migration, for example), stop the service and launch a shell in a temporary container instead. This does not initialize the database, apply migrations, or start the server:

```bash
systemctl --user stop codehelp

podman run --rm -it \
    --env-file .env \
    -v ./instance:/var/instance:Z \
    gen-ed /bin/bash
```

After a failed migration, run `flask migrate` in that shell to see each migration's status and apply or retry them interactively. A backup of the database is saved in the instance directory's `backups/` folder before migrations are applied.

The entrypoint creates a `.initialized` file in the instance directory once the database is initialized. If that file is missing but a database exists, initialization fails rather than overwriting the database. If you know the database is complete (e.g., it came from an existing non-container deployment), create the file and start the service again:

```bash
touch ./instance/.initialized
```

## Reverse Proxy

In production, run a reverse proxy (Caddy, Traefik, etc.) on the same machine to handle HTTPS and forward requests to `http://127.0.0.1:8080`. Then set this in `.env` and restart the application:

```
FLASK_APP_BEHIND_PROXY=1
```

**Why this is needed:** The proxy connects to the application over plain HTTP, so the application can't see on its own that the user is visiting, for example, `https://codehelp.example.com`. The proxy passes that information along in `X-Forwarded-*` headers, and this setting tells the application to use them. Without it, the application generates `http://` links, and logins through Google, Microsoft, or GitHub can fail.

**When it is safe:** Anyone can put false values in these headers, so the application must only receive requests that came through your proxy. The `127.0.0.1:` prefix in `PublishPort` ensures this by blocking connections from other machines. If you aren't using a proxy, leave the setting out.

The setting assumes exactly one proxy. If requests pass through more than one (e.g., a CDN and then your own proxy), the application may see the wrong address or scheme.

### Configure the Proxy

The proxy must send the original hostname, scheme (`https`), and client address to the application. Caddy, lighttpd, and Traefik do this by default. nginx does not, so add these lines next to its `proxy_pass` directive:

```nginx
proxy_set_header Host              $host;
proxy_set_header X-Forwarded-Host  $host;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_set_header X-Forwarded-For   $remote_addr;
```

### Check the Setup

As an instructor in any class, open its **Configure Class** page. The **Access/Join Link** shown there should start with `https://` and your site's hostname. If it starts with `http://`, check that `FLASK_APP_BEHIND_PROXY` is set and that the proxy sends `X-Forwarded-Proto`. If the hostname is wrong, check the proxy's `Host` and `X-Forwarded-Host` headers.
