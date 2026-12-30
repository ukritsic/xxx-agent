# identity

Keycloak setup for development: one realm with the demo users, and a login page that looks like the web app. It only authenticates. Permissions are not here but in PostgreSQL, see [Who may do what](../README.md#who-may-do-what).

## How it fits in

There is no code or Dockerfile here. The `identity` service in `compose.yaml` runs the stock Keycloak image in development mode and mounts these files.

| Who | What for |
|---|---|
| Browser, sent by `client-app` | Sign-in, on `http://localhost:8180` (`IDENTITY_PORT`), bound to this machine only |
| `agent-runtime` API | Reads the signing keys from `http://identity:8080` to check access tokens |
| `make token` | Gets a token for `admin_t1`, or another user with `user=` |

The service is on the `edge` network. The token issuer is always the `localhost` address, although the API fetches the keys by the service name.

## Layout

| File | What it is |
|---|---|
| `realm.json` | The realm `file-agent`: settings, clients and users |
| `theme/theme.properties` | Login theme: builds on Keycloak's `base` theme and uses the web app's stylesheet |
| `theme/template.ftl` | The frame around every Keycloak page, with the same markup as `client-app/src/SignedOut.tsx` |

## What realm.json sets up

| Client | What it is for |
|---|---|
| `agent-runtime` | Stands for the API. Bearer only, nobody signs in with it. Tokens name it as their audience |
| `client-app` | The web app. Public client, authorization code flow with PKCE (S256), redirects to the web app's address only |
| `dev-cli` | Local use only. Public client that trades a user name and password for a token, for `curl` and `make token` |

`client-app` and `dev-cli` add the audience `agent-runtime` to the access token, and the claims `email` and `email_verified`.

The demo users are `admin_t1` and `admin_t2`. Each has a verified email, a fixed `id` and the password from `DEMO_USER_PASSWORD`.

| Setting | Value |
|---|---|
| Access token lifetime | 300 seconds |
| Self-registration | Off |
| Brute force protection | On |
| Email | Only an admin can change it. The API accepts it only when verified, and matches it in lowercase to the `members` table |

## Configuration

`compose.yaml` passes these to the container. The values come from `.env`.

| Variable | What it does | Default |
|---|---|---|
| `IDENTITY_ADMIN_PASSWORD` | Password of the admin console's `admin` user | None, required |
| `DEMO_USER_PASSWORD` | Password of both demo users, filled into `realm.json` | None, required |
| `IDENTITY_PORT` | Port on this machine, also part of the token issuer | `8180` |
| `CLIENT_PORT` | Port of the web app. Becomes `CLIENT_URL` in `realm.json` | `3000` |

## Data

Keycloak starts with `start-dev --import-realm`, and its database is inside the container, with no volume.

- The realm is imported when the container is new. A restart keeps the existing realm and does not read `realm.json` again.
- Removing or recreating the container loses everything made in the admin console: users, password changes and settings. `make down` removes it too.
- A user created again in the console gets a new `id` (the token's `sub`), and no longer owns their earlier chats and files. So put lasting users in `realm.json` with an `id` that never changes.

To load changes to `realm.json`, which signs everyone out:

```bash
docker compose up -d --force-recreate identity
```

A new user also needs a row in `members`, see [Add a tenant or user](../README.md#add-a-tenant-or-user).

## Change the login page

| Mounted from | To, under `/opt/keycloak/themes/file-agent/login/` |
|---|---|
| `identity/theme/theme.properties` | `theme.properties` |
| `identity/theme/template.ftl` | `template.ftl` |
| `client-app/src/styles.css` | `resources/css/app.css` |

All three are read-only. Colours and layout are changed in `client-app/src/styles.css`. If you change the markup in `template.ftl`, keep `client-app/src/SignedOut.tsx` the same. If a change does not show after reloading the page, recreate the container as above.

A new file in `theme/` also needs its own mount in `compose.yaml`.
