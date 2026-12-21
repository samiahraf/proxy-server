#!/usr/bin/env python3
"""GET-only proxy API server.

Serves live data straight from proxydb.sqlite (the checker keeps it fresh).
Defaults to 127.0.0.1 (local only). To expose it on the network you need
to opt in explicitly:

    python api.py --host 0.0.0.0 --port 8899 --key mysecret

Then call: http://<host>:8899/proxies?limit=50&key=mysecret
(put it behind a firewall / allowlist your IPs).

Endpoints (all GET):
    /                         usage text
    /proxies?limit=50&...     filtered alive proxies (txt or json)
    /grab?limit=10&...        live-verify and return only passers
    /dead?limit=100           dead proxies
    /stats                    pool + DB stats as JSON

/proxies params:
    limit=N        max results (default 50, 0 = all)
    offset=N       pagination
    protocol=...   comma list: http,https,socks4,socks5
    country=US     exact country (default US; "any" for all alive)
    port=...       comma list / ranges: 8080,3128,8000-9999
    port_min=N     range filter (with port_max)
    min_ok=N       at least N successful checks
    max_latency=N  milliseconds
    random=1       shuffle before slicing
    sort=latency   latency (default) | ok | random
    format=txt     txt = ip:port lines, json = objects (default json)
    key=...        API key (if server was started with --key)
"""

import argparse
import json
import random
import sqlite3
import subprocess
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

BASE = Path(__file__).resolve().parent
DB = BASE / "data" / "proxydb.sqlite"
API_KEY = None

MAX_RANGE = 20000


def qdb():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


class BadParam(ValueError):
    pass


def parse_ports(spec):
    ports = set()
    for part in unquote(spec).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, b = (int(x) for x in part.split("-", 1))
                if b < a:
                    return set(), f"reversed range '{part}'"
                if b - a + 1 > MAX_RANGE:
                    return set(), f"range '{part}' too large (max {MAX_RANGE})"
                ports.update(range(a, b + 1))
            else:
                ports.add(int(part))
        except ValueError:
            return set(), f"invalid port '{part}'"
    return ports, None


def parse_int(q, name):
    try:
        v = q.get(name, [""])[0]
        return int(v) if v else None
    except ValueError:
        return None


def get_proxies(q):
    where = ["status='alive'"]
    params = []
    country = q.get("country", ["US"])[0]
    if country and country != "any":
        where.append("country=?")
        params.append(country.upper())
    elif country == "any":
        where[0] = "status IN ('alive','alive-nonus')"
    proto = q.get("protocol", [""])[0]
    if proto:
        plist = [p.strip().lower() for p in proto.split(",") if p.strip()]
        if plist:
            where.append("(" + " OR ".join("protocol LIKE ?" for _ in plist) + ")")
            params += [f"%{p}%" for p in plist]
    ports = None
    if q.get("port", [""])[0]:
        ports, perr = parse_ports(q["port"][0])
        if perr:
            raise BadParam(perr)
        if not ports:
            return []
        if len(ports) > 500:
            where.append("port BETWEEN ? AND ?")
            params += [min(ports), max(ports)]
            ports = None
    for flag, sqlfrag in (("port_min", "port>=?"), ("port_max", "port<=?"),
                          ("min_ok", "ok_count>=?"), ("max_latency", "latency_ms<=?")):
        val = parse_int(q, flag)
        if val is not None:
            where.append(sqlfrag)
            params.append(val)
    sql = ("SELECT ip, port, protocol, country, latency_ms, ok_count, last_checked "
           f"FROM proxies WHERE {' AND '.join(where)}")
    order = q.get("sort", ["latency"])[0]
    sql += " ORDER BY " + ("RANDOM()" if order == "random" else
                           "ok_count DESC" if order == "ok" else "latency_ms ASC")
    limit = parse_int(q, "limit")
    offset = max(0, parse_int(q, "offset") or 0)
    if limit is None:
        limit = 50
    limit = max(0, limit)
    if ports is None and limit > 0 and q.get("random", ["0"])[0] != "1":
        rows = qdb().execute(sql + " LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return rows
    rows = qdb().execute(sql, params).fetchall()
    if ports:
        rows = [r for r in rows if r[1] in ports]
    if q.get("random", ["0"])[0] == "1":
        random.shuffle(rows)
    return rows[offset:] if limit == 0 else rows[offset:offset + limit]


def get_dead(q):
    limit = parse_int(q, "limit") or 100
    limit = max(0, min(limit, 10000))
    return qdb().execute(
        "SELECT ip, port, fails, last_checked FROM dead_proxies"
        " ORDER BY last_checked DESC LIMIT ?",
        (limit,),
    ).fetchall()


def get_stats():
    with qdb() as conn:
        by_status = dict(conn.execute("SELECT status, COUNT(*) FROM proxies GROUP BY status").fetchall())
        alive_by_proto = dict(conn.execute(
            "SELECT protocol, COUNT(*) FROM alive_us GROUP BY protocol").fetchall())
        alive_by_country = dict(conn.execute(
            "SELECT country, COUNT(*) FROM proxies WHERE status='alive'"
            " GROUP BY country ORDER BY 2 DESC LIMIT 10").fetchall())
        runs = conn.execute(
            "SELECT stage, tested, alive, dead, started FROM runs"
            " ORDER BY id DESC LIMIT 5").fetchall()
    return {"by_status": by_status, "alive_us_by_protocol": alive_by_proto,
            "alive_by_country_top10": alive_by_country, "recent_runs": runs}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if API_KEY and q.get("key", [""])[0] != API_KEY:
            self._send(403, b"invalid or missing key", "text/plain")
            return
        try:
            if url.path in ("/proxies", "/alive"):
                rows = get_proxies(q)
                if q.get("format", ["json"])[0] == "txt":
                    self._send(200, "".join(f"{r[0]}:{r[1]}\n" for r in rows).encode(),
                               "text/plain")
                else:
                    data = [{"ip": r[0], "port": r[1], "protocol": r[2], "country": r[3],
                             "latency_ms": r[4], "ok_count": r[5], "last_checked": r[6]}
                            for r in rows]
                    self._send(200, json.dumps(data, indent=1).encode(),
                               "application/json")
            elif url.path == "/grab":
                self._grab(q)
            elif url.path == "/dead":
                self._send(200, "".join(f"{r[0]}:{r[1]}\n" for r in get_dead(q)).encode(),
                           "text/plain")
            elif url.path == "/stats":
                self._send(200, json.dumps(get_stats(), indent=1).encode(),
                           "application/json")
            elif url.path == "/":
                self._send(200, __doc__.encode(), "text/plain")
            else:
                self._send(404, b"not found - see /", "text/plain")
        except BadParam as exc:
            self._send(400, f"bad parameter: {exc}".encode(), "text/plain")
        except Exception as exc:
            self._send(500, f"error: {type(exc).__name__}: {exc}".encode(), "text/plain")

    def _grab(self, q):
        # select per filters, re-check every one, return only the ones that pass
        want = parse_int(q, "limit") or 10
        cap = parse_int(q, "cap") or 500
        want = max(1, min(want, cap))
        rows = get_proxies({**q, "limit": [str(want)]})
        txt = q.get("format", ["json"])[0] == "txt"
        if not rows:
            empty = {"requested": want, "available": 0, "verified_alive": 0, "proxies": []}
            self._send(200, ("" if txt else json.dumps(empty, indent=1)).encode(),
                       "text/plain" if txt else "application/json")
            return
        tmp = Path(BASE / "data" / f"_grab_{uuid.uuid4().hex}.txt")
        tmp.write_text("".join(f"{r[0]}:{r[1]}:{r[2]}\n" for r in rows), encoding="utf-8")
        try:
            out = subprocess.run(
                [sys.executable, "-I", str(BASE / "checker.py"), "verify",
                 "--file", str(tmp), "--db", str(DB), "--workers", "100"],
                capture_output=True, text=True, timeout=300,
            )
            payload = [ln for ln in out.stdout.strip().splitlines() if ln.startswith("[")]
            if out.returncode != 0 or not payload:
                detail = (out.stderr or out.stdout or "no output").strip().splitlines()
                self._send(503, f"verify failed (rc={out.returncode}): "
                           f"{detail[-1][:200] if detail else '?'}".encode())
                return
            alive = json.loads(payload[-1])
        except subprocess.TimeoutExpired:
            self._send(504, b"verify timed out - try a smaller limit")
            return
        finally:
            tmp.unlink(missing_ok=True)
        if txt:
            self._send(200, "".join(f"{r['ip']}:{r['port']}\n" for r in alive).encode(),
                       "text/plain")
        else:
            self._send(200, json.dumps(
                {"requested": len(rows), "verified_alive": len(alive), "proxies": alive},
                indent=1).encode(), "application/json")

    def log_message(self, *a):
        pass


def main():
    global API_KEY, DB
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--host", default="127.0.0.1",
                    help="default local-only; 0.0.0.0 to serve the network")
    ap.add_argument("--key", help="require ?key= on every request")
    args = ap.parse_args()
    DB = Path(args.db)
    API_KEY = args.key
    if not DB.exists():
        print(f"DB not found: {DB} - run checker.py sync first")
        return 2
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    note = "key=REQUIRED" if API_KEY else "NO KEY (local only)"
    print(f"proxy API on {args.host}:{args.port}  [{note}]")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
