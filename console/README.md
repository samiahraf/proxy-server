# ProxyFarm Console

A React dashboard for the proxy-server Python backend. Inspect pool health, browse verified endpoints, review source schedules and follow checker runs. The console replaces the built-in HTML dashboard, not the collector or SQLite database.

## Run a local preview

Use Node.js 22.12+ and npm. From the console project directory:

```sh
npm ci
npm run dev
```

Open the URL printed by Vite. Without a Python backend the console displays labeled demo data. Demo actions never contact proxy endpoints. Read the [User Guide](#user-guide) for everyday workflows.

## Connect the Python server

1. Build the frontend: `npm run build` (produces `dist/index.html`).
2. From the parent directory, start the launcher:

```sh
python console.py --host 127.0.0.1 --port 8901
```

The launcher loads the bundled HTML and serves it through `web.py`'s
existing handlers. Same database, same routes, same CLI options. The
separate `api.py` on port 8899 is not required for the console to work.

For a key-protected instance, start with `--key YOUR_SECRET` and enter
the key under Settings in the UI.

To roll back, stop `console.py` and start `web.py` instead.

## Data and access

The browser reads same-origin `/api/stats`, `/api/alive`, `/api/dead`, `/api/sources` and `/api/action`. Live Grab uses `/api/grab`. Operator jobs use POST requests to `/action/check` and `/action/rescrape`. Updating the page does not start a job. Keep the scheduler running separately for regular updates.

Keep the service on loopback or behind authenticated HTTPS. Never expose the management routes publicly. For a key-protected instance, start the server with its `--key` option and enter the key under Settings. The existing server requires keys in query strings. Redact request URLs in access logs. Keys stay in page memory and must be reentered after reload.

## Maintenance

Run `npx tsc --noEmit` and `npm run build` after changes, then restart
`console.py`. Theme preferences persist locally; chart samples are kept
only for the current session.
