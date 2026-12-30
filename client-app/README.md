# client-app

The web app for customers: sign in, upload files, ask questions, read answers next to their sources, and manage agents. It does not decide what anybody may do. The token only says who the user is, and the API checks every request (see [Who may do what](../README.md#who-may-do-what)).

Built with React 19 and TypeScript, bundled by Vite, and served as static files by nginx. Sign-in uses `oidc-client-ts` and `react-oidc-context`. Answers are rendered with `react-markdown` and `remark-gfm`. The font is Geist, shipped with the app. There is no router or state library.

## How it fits in

```
browser ──> client (nginx) ──/api/──> api:8000
   └──────> identity (Keycloak), directly
```

- In Compose the service is `client`. It listens on 8080 in the container, published as `127.0.0.1:3000` (`CLIENT_PORT`).
- It is only on the `edge` network, and starts after `api` and `identity` are healthy.
- nginx passes `/api/...` to `http://api:8000/...`. The page and the API share an origin, so the API needs no CORS rules.
- The browser talks to Keycloak itself, at `IDENTITY_URL`.
- [identity](../identity/README.md) reuses this app's look. Compose mounts `src/styles.css` into Keycloak's login theme, and `identity/theme/template.ftl` has the same markup as `SignedOut.tsx`. A change to either shows on the login page too.

## Layout

| File | What it has |
|---|---|
| `src/main.tsx` | Start: loads `/config.json`, sets up sign-in |
| `src/SignedOut.tsx` | The page shown while nobody is signed in |
| `src/Workspace.tsx` | The signed-in app: loads the account, files, chats, reports and agents, and switches pages |
| `src/Sidebar.tsx` | Chat list (search, rename, delete), links to Files, Reports and Agents, account menu |
| `src/Chat.tsx` | One chat: sends questions, follows the run, approvals, source buttons |
| `src/Composer.tsx` | Question box, with the menus for files, agent and tools |
| `src/SourcePanel.tsx` | The cited page, lines or sheet |
| `src/Divider.tsx` | The line between chat and source, which can be dragged |
| `src/Library.tsx` | Files and Reports pages |
| `src/UseCases.tsx` | Agents page and form, for admins |
| `src/api.ts` | Every call to the API, its types, and the event stream |
| `src/turn.ts` | Builds one question and its answer from run events |
| `src/highlight.ts` | Picks the sentences to highlight |
| `src/Markdown.tsx` | Renders answers and reports |
| `src/Menu.tsx`, `src/ConfirmDelete.tsx`, `src/Icons.tsx` | Drop-down panel, delete dialog, icons |
| `src/stored.ts`, `src/tools.ts` | Settings kept in the browser, and display names of the tools |
| `src/styles.css` | All styles, light and dark |
| `nginx.conf.template` | Static files, API proxy, `/config.json`, security headers |
| `Dockerfile` | Builds with Node 24, serves with unprivileged nginx |

## Interface

What it asks of the API ([agent-runtime](../agent-runtime/README.md)). All paths are under `/api`, with the access token as a bearer token.

| For | Calls |
|---|---|
| Account | `GET /me` |
| Files | `GET /files`, `POST /files`, `DELETE /files/{id}`, `GET /files/{id}/source` |
| Chats | `GET /conversations`, `GET /conversations/{id}/messages`, `PATCH` and `DELETE /conversations/{id}` |
| Runs | `POST /ask`, `GET /runs/{id}/events`, `POST /runs/{id}/approvals/{approval_id}`, `POST /runs/{id}/cancel` |
| Agents | `GET /use-cases`, `POST /use-cases`, `PUT /use-cases/{id}` |
| Reports | `GET /reports` |

## Sign-in

Authorization code flow with PKCE, against the public client `client-app` in the Keycloak realm `file-agent`, with the scope `openid profile`.

1. `main.tsx` reads `authority` and `client_id` from `/config.json`.
2. With nobody signed in, it goes straight to the Keycloak login form. After a failure it waits for a click on **Try again**, so a broken setup cannot loop.
3. Keycloak sends the browser back to the app's origin. The query string is then removed from the address bar.
4. Tokens stay in the tab's session storage and are renewed in the background. `api.ts` reads the current token for each request.

The client, its redirect addresses and the `agent-runtime` audience of the token are set in `identity/realm.json`.

## How answers arrive

`POST /ask` answers with server-sent events. `api.ts` reads them with `fetch`, not `EventSource`, and `applyEvent` in `turn.ts` turns each one into what is on screen.

| Event | Effect |
|---|---|
| `run_started` | Stores the run and chat IDs |
| `token` | Adds text to the current step |
| `step_reset` | Drops the text of a step, because the model call is repeated |
| `tool_started`, `tool_finished` | A line per tool. It opens to show the sources or the error code |
| `approval_required` | Shows the tool's input with **Approve** and **Reject**. The stream ends here, and is followed again after the decision |
| `done` | The final answer replaces the streamed one, and brings the citations |

The run lives on the server. If the connection drops, the app reads `GET /runs/{id}/events` with `Last-Event-ID`, waiting longer after each failure, up to 10 seconds. It gives up if the API refuses (a status below 500), or if it never learned the run ID. Opening a chat whose last question has no answer follows its run the same way.

Answers can quote untrusted files and web pages, so `Markdown.tsx` renders no raw HTML and no images. Links open in a new tab and show their address on hover.

## The source panel

A citation with a `file_id` opens the panel, which asks `GET /files/{id}/source` for that place. A citation without one is a web page, and is a plain link. On screens at least 1101 px wide, the panel opens by itself on a source of the latest finished answer, preferring one with filtered rows.

A spreadsheet source is shown as a table, with its filter conditions. Text is highlighted by `highlight.ts`, in the browser:

1. Lines that a PDF broke at the margin are joined again.
2. The text is split into sentences and words with `Intl.Segmenter`. Latin words of one to three letters are ignored. Headings are never marked.
3. A sentence must share at least two words with the answer. The source names are removed from the answer first, or they would match every page.
4. Words that are rare on the page count more, and the score is adjusted for sentence length.
5. The three best scores set the cut-off, and a sentence also needs 60% of the best score. With no match, nothing is marked.

## Configuration

Nothing is set at build time. nginx fills `nginx.conf.template` when the container starts.

| Variable | What it does | Set by |
|---|---|---|
| `IDENTITY_URL` | Keycloak's address as the browser sees it. Goes into `/config.json` and into the `connect-src` of the Content-Security-Policy | `compose.yaml`: `http://localhost:8180`, following `IDENTITY_PORT` |

The realm `file-agent` and the client ID `client-app` are written in the template.

## Data

The server stores nothing. The browser keeps the tokens in session storage, and two layout choices in local storage: `sidebar-hidden` and `chat-share`.

## Run and test

Run the app as part of the stack (see [Run](../README.md#run)). After a change here, build the container again:

```bash
docker compose up -d --build client
```

To type-check and build without Docker, in `client-app/`:

```bash
npm ci
npm run build
```

`build` is the only npm script, and there are no automated tests.

There is no Vite dev server setup. `vite.config.js` has no proxy for `/api`, and only nginx serves `/config.json`, so the app does not start under `vite` alone.

## Good to know

- nginx accepts request bodies up to 51 MB, just above the API's default upload limit of 50 MB. Raise both together.
- `proxy_buffering off` is what lets answers stream through nginx.
- The Content-Security-Policy allows only this origin, plus connections to Keycloak. Scripts, styles or fonts from a CDN would be blocked.
- `index.html` is checked for a newer version on every load, so browsers do not keep an old app.
- The chat stays in the page while another page is shown, so an answer keeps streaming.
- The screen widths in `Chat.tsx` and `Sidebar.tsx`, and the minimum widths in `Divider.tsx`, are repeated in `styles.css`. Change them together.
- The web tools start switched off. The Tools menu can only narrow what the user's role and the agent allow.
- The web app says "agent" where the API says "use case" (see [Add an agent](../README.md#add-an-agent-use-case)).
