# Deployment guide

Everything here is stdlib-only Python — no pip installs, no node, no database server.
The whole system is 6 scripts plus the `sources_*.txt` lists and a `data/` folder that
builds itself.

## 0. What runs what

| Process | Purpose | Cadence |
|---------|---------|---------|
| `scheduler.py run` | refetch sources at their own intervals, rebuild the pool, sync+recheck the DB | every 15 min (Task Scheduler) |
| `api.py` | GET API for other machines (`/proxies`, `/grab`, `/dead`, `/stats`) | always on |
| `web.py` | dashboard console | always on |

They share `data/proxydb.sqlite` (WAL mode) — safe to run together.

## 1. Copy the project

Copy the whole repo folder to the server, e.g. `C:\proxyfarm`.
You can leave out `data/raw/` (the per-source download cache, hundreds of MB) — it
rebuilds on the first run. Keep `sources_*.txt`, the `.py` files, and `DEPLOY.md`.

If you bring the old `data/proxydb*.sqlite` along, delete it first so the DB starts
clean (statuses from a different machine's vantage point are not meaningful):

```powershell
Remove-Item "C:\proxyfarm\data\proxydb*.sqlite*" -ErrorAction SilentlyContinue
```

## 2. Python

Install Python 3.11+ from python.org and tick **Add python.exe to PATH**.
Verify:

```powershell
python --version
```

## 3. First run — build the pool (2–3 min)

```powershell
cd C:\proxyfarm
python -I pipeline.py
```

Expect roughly: 500+ sources fetched, ~5.7M raw entries, ~660k unique proxies written
to `data\proxies_all.json` / `.txt`.

## 4. Seed the health-check DB

```powershell
python -I checker.py sync
```

```powershell
python -I checker.py recheck --batch 20000 --workers 300
```

`sync` inserts every pool proxy as `unknown`. `recheck` tests them (TCP then HTTP),
routes working US ones to the alive set and failures to retry/dead. Run the recheck a
few times (or let the scheduler do it every 15 min) — the alive set fills up as the
pool gets worked through.

Check where you are at any time:

```powershell
python -I checker.py stats
```

## 5. Schedule the scheduler (every 15 minutes)

```powershell
schtasks /Create /TN "proxyfarm-scheduler" /TR "python -I C:\proxyfarm\scheduler.py run" /SC MINUTE /MO 15 /RL HIGHEST /F
```

It only fetches what is actually due, so most runs take seconds. Each run also calls
`checker.py sync` + `recheck --batch 3000`, so new proxies get tested and dead ones get
retried automatically.

Run it once by hand to confirm:

```powershell
schtasks /Run /TN "proxyfarm-scheduler"
```

## 6. Start the API and the console

Console window (simplest — leave two windows open):

```powershell
cd C:\proxyfarm
python -I api.py --host 0.0.0.0 --port 8899 --key CHANGE_ME
```

```powershell
cd C:\proxyfarm
python -I web.py --host 0.0.0.0 --port 8901 --key CHANGE_ME
```

Survive reboots — create startup tasks (run as the same user, "Run whether user is
logged on or not" if you want it headless):

```powershell
schtasks /Create /TN "proxyfarm-api" /TR "python -I C:\proxyfarm\api.py --host 0.0.0.0 --port 8899 --key CHANGE_ME" /SC ONSTART /RL HIGHEST /F
```

```powershell
schtasks /Create /TN "proxyfarm-web" /TR "python -I C:\proxyfarm\web.py --host 0.0.0.0 --port 8901 --key CHANGE_ME" /SC ONSTART /RL HIGHEST /F
```

## 7. Firewall — allow only your machines

Never leave 8899/8901 open to the internet without a key. Restrict by source IP as well:

```powershell
New-NetFirewallRule -DisplayName "proxyfarm web" -Direction Inbound -Protocol TCP -LocalPort 8901 -Action Allow -RemoteAddress YOUR.HOME.IP
```

```powershell
New-NetFirewallRule -DisplayName "proxyfarm api" -Direction Inbound -Protocol TCP -LocalPort 8899 -Action Allow -RemoteAddress YOUR.HOME.IP
```

Then from your own machine: `http://<rdp-ip>:8901/?key=CHANGE_ME`

## 8. Verify it is healthy

```powershell
python -I checker.py stats
```

```powershell
curl "http://127.0.0.1:8899/stats?key=CHANGE_ME"
```

```powershell
curl "http://127.0.0.1:8899/grab?limit=5&format=txt&key=CHANGE_ME"
```

`/grab` returns only proxies that pass a live check at that moment. If it returns
nothing, the alive pool is still filling — run more recheck batches.

## 9. Daily operation

- Nothing to do. The scheduler keeps sources fresh, the checker keeps the DB honest,
  `/grab` always serves freshly verified proxies.
- If alive counts look low, run a bigger pass by hand:
  `python -I checker.py recheck --batch 50000 --workers 400`
- Logs: `data\action_logs\` (web-triggered actions), `data\raw\<list>\manifest.json`
  (per-source fetch status).

## 10. Troubleshooting

| Symptom | Fix |
|---------|-----|
| `python` not found in Task Scheduler | use the full path, e.g. `C:\Python312\python.exe -I ...` |
| Port already in use | change `--port`, or find the owner with `Get-NetTCPConnection -LocalPort 8901` |
| Web/API unreachable from outside | check the firewall rule and that the task is actually running (`schtasks /Query /TN proxyfarm-web`) |
| `database is locked` | should not happen (WAL) — if it does, make sure only one `recheck` runs at a time; the web action button already refuses a second job |
| Everything shows 0 alive | the pool section being checked is stale; let it run — the alive set grows as `recheck` walks the pool |
| Sources all "due" | the scheduler task is not running; `schtasks /Run /TN proxyfarm-scheduler` |
