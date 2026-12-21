#!/usr/bin/env python3
"""Proxy health checker with SQLite backend.

Two-stage checking:
    tcp  - raw TCP connect (fast, weeds out obviously dead)
    http - real HTTP GET through the proxy to ip-api.com (confirms it works,
           gets country + latency). Only run on TCP-alive proxies.

DB schema (data/proxydb.sqlite, WAL mode):
    proxies(ip, port, protocol, status, country, latency_ms,
            last_checked, fails, ok_count)
    runs(id, started, stage, tested, alive, dead)

Usage:
    python checker.py tcp   [--input data/proxies_us_full.txt] [--workers 300]
    python checker.py http  [--max 5000] [--country US]
    python checker.py sync
    python checker.py recheck [--batch 20000] [--workers 300]
    python checker.py stats
    python checker.py verify --file <path> [--workers 100]
"""

import concurrent.futures
import json
import socket
import sqlite3
import ssl
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
DB = DATA / "proxydb.sqlite"
ALIVE_TXT = DATA / "proxies_alive_us.txt"
ALIVE_JSON = DATA / "proxies_alive_us.json"

TCP_TIMEOUT = 3.0
HTTP_TIMEOUT = 8.0
TARGET = "http://ip-api.com/json?fields=status,countryCode,query"

SCHEMA = """
CREATE TABLE IF NOT EXISTS proxies (
  ip TEXT, port INTEGER, protocol TEXT,
  status TEXT,
  country TEXT, latency_ms REAL,
  last_checked TEXT, fails INTEGER DEFAULT 0, ok_count INTEGER DEFAULT 0,
  PRIMARY KEY (ip, port)
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, started TEXT, stage TEXT,
  tested INTEGER, alive INTEGER, dead INTEGER
);
CREATE VIEW IF NOT EXISTS alive_us AS
  SELECT ip, port, protocol, latency_ms, country, ok_count
  FROM proxies WHERE status='alive' AND country='US';
CREATE VIEW IF NOT EXISTS dead_proxies AS
  SELECT ip, port, fails, last_checked FROM proxies WHERE status='dead';
"""

DB_PATH = DB  # can be overridden with --db


def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db():
    with db() as c:
        c.executescript(SCHEMA)


def load_input(path):
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        ip, _, port = line.rpartition(":")
        rows.append((ip, int(port)))
    return rows


# -- tcp stage ----------------------------------------------------------

def tcp_check(pair):
    ip, port = pair
    t0 = time.monotonic()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(TCP_TIMEOUT)
        s.connect((ip, port))
        s.close()
        return ip, port, True, (time.monotonic() - t0) * 1000, None
    except Exception as exc:
        try:
            s.close()
        except Exception:
            pass
        return ip, port, False, None, type(exc).__name__


def stage_tcp(rows, workers):
    print(f"tcp: {len(rows)} targets, {workers} workers")
    init_db()
    with db() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO proxies (ip, port, protocol, status, last_checked)"
            " VALUES (?,?,'auto','unknown',?)",
            [(ip, port, "") for ip, port in rows],
        )
    alive = dead = 0
    batch = []
    t0 = time.monotonic()
    # use our own connection and commit per batch - holding one write txn
    # for the whole stage would block api/web readers until it's done
    conn = db()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for ip, port, ok, ms, err in pool.map(tcp_check, rows):
                if ok:
                    alive += 1
                    batch.append((ms, 1, ip, port))
                else:
                    dead += 1
                    batch.append((None, 0, ip, port))
                if len(batch) >= 2000:
                    conn.executemany(_TCP_UPDATE, batch)
                    conn.commit()
                    batch = []
                    print(f"  {alive + dead}/{len(rows)} ({alive} alive)", flush=True)
            if batch:
                conn.executemany(_TCP_UPDATE, batch)
                conn.commit()
    finally:
        conn.close()
    with db() as conn:
        conn.execute(
            "INSERT INTO runs (started, stage, tested, alive, dead)"
            " VALUES (datetime('now'),'tcp',?,?,?)",
            (alive + dead, alive, dead),
        )
    print(f"tcp done in {time.monotonic() - t0:.0f}s: {alive} alive, {dead} dead")


_TCP_UPDATE = (
    "UPDATE proxies SET"
    "  status=CASE WHEN ?2=1 THEN 'tcp-alive'"
    "    ELSE (CASE WHEN fails+1>=3 THEN 'dead' ELSE 'tcp-fail' END) END,"
    "  latency_ms=COALESCE(?1, latency_ms),"
    "  last_checked=datetime('now'),"
    "  fails=CASE WHEN ?2=0 THEN fails+1 ELSE 0 END"
    " WHERE ip=?3 AND port=?4"
)


# -- http stage ---------------------------------------------------------

def recv_exact(s, n):
    """Read exactly n bytes - SOCKS replies can be split across segments."""
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise OSError("connection closed during handshake")
        buf += chunk
    return buf


def socks_http(ip, port, ver, timeout=HTTP_TIMEOUT):
    """HTTP GET through SOCKS4/5 via raw socket (urllib can't do socks)."""
    s = socket.create_connection((ip, port), timeout=timeout)
    s.settimeout(timeout)
    try:
        if ver == 5:
            s.sendall(b"\x05\x01\x00")
            if recv_exact(s, 2) != b"\x05\x00":
                raise OSError("socks5 handshake refused")
            host = b"ip-api.com"
            s.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + (80).to_bytes(2, "big"))
            head = recv_exact(s, 4)
            if head[1] != 0:
                raise OSError("socks5 connect failed")
            extra = {1: 4, 4: 16}.get(head[3])
            if extra is None:
                raise OSError("socks5 bad atyp")
            recv_exact(s, extra + 2)
        else:
            s.sendall(b"\x04\x01" + (80).to_bytes(2, "big") +
                      socket.inet_aton(socket.gethostbyname("ip-api.com")) + b"\x00")
            if recv_exact(s, 8)[1] != 0x5A:
                raise OSError("socks4 connect failed")
        s.sendall(
            b"GET /json?fields=status,countryCode,query HTTP/1.1\r\n"
            b"Host: ip-api.com\r\nUser-Agent: Mozilla/5.0\r\n"
            b"Connection: close\r\n\r\n"
        )
        data = b""
        while len(data) < 65536:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        if b"\r\n\r\n" not in data:
            raise OSError("no HTTP header in response")
        j = json.loads(data.split(b"\r\n\r\n", 1)[1])
        if j.get("status") != "success":
            raise OSError(f"target said {j.get('status')!r}")
        return j.get("countryCode")
    finally:
        s.close()


def http_check(pair_proto):
    ip, port, protocol = pair_proto
    t0 = time.monotonic()
    try:
        if protocol and protocol.startswith("socks"):
            ver = 5 if "5" in protocol else 4
            cc = socks_http(ip, port, ver)
        else:
            proxy_url = f"http://{ip}:{port}"
            handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
            opener = urllib.request.build_opener(handler)
            req = urllib.request.Request(TARGET, headers={"User-Agent": "Mozilla/5.0"})
            with opener.open(req, timeout=HTTP_TIMEOUT) as resp:
                body = json.loads(resp.read(4096))
            if body.get("status") != "success":
                raise OSError(f"target said {body.get('status')!r}")
            cc = body.get("countryCode")
        ms = (time.monotonic() - t0) * 1000
        return ip, port, True, ms, cc
    except Exception:
        return ip, port, False, None, None


HTTP_UPDATE = (
    "UPDATE proxies SET"
    "  status=CASE WHEN ?1 IS NOT NULL THEN 'alive'"
    "    ELSE (CASE WHEN fails+1>=3 THEN 'dead' ELSE 'http-fail' END) END,"
    "  latency_ms=COALESCE(?1, latency_ms),"
    "  country=COALESCE(?2, country),"
    "  last_checked=datetime('now'),"
    "  ok_count=CASE WHEN ?1 IS NOT NULL THEN ok_count+1 ELSE ok_count END,"
    "  fails=CASE WHEN ?1 IS NULL THEN fails+1 ELSE 0 END"
    " WHERE ip=?3 AND port=?4"
)


def apply_http_results(batch):
    if not batch:
        return
    with db() as conn:
        conn.executemany(HTTP_UPDATE, batch)


def stage_http(country, max_n, workers, rows=None):
    init_db()
    if rows is None:
        with db() as conn:
            rows = conn.execute(
                "SELECT ip, port, COALESCE(protocol,'auto')"
                " FROM proxies WHERE status='tcp-alive'"
            ).fetchall()
        if max_n:
            rows = rows[:max_n]
    print(f"http: {len(rows)} targets, {workers} workers, country={country or 'none'}")
    alive = dead = 0
    t0 = time.monotonic()
    batch = []
    with db() as conn, concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for ip, port, ok, ms, cc in pool.map(http_check, rows):
            if ok:
                alive += 1
                batch.append((ms, cc, ip, port))
            else:
                dead += 1
                batch.append((None, cc, ip, port))
            if len(batch) >= 200:
                apply_http_results(batch)
                batch = []
                print(f"  {alive + dead}/{len(rows)} ({alive} alive)", flush=True)
        apply_http_results(batch)
    with db() as conn:
        conn.execute(
            "INSERT INTO runs (started, stage, tested, alive, dead)"
            " VALUES (datetime('now'),'http',?,?,?)",
            (alive + dead, alive, dead),
        )
        # working proxy with a non-US country goes to a separate bucket
        conn.execute(
            "UPDATE proxies SET status='alive-nonus'"
            " WHERE status='alive' AND country IS NOT NULL AND country<>'US'"
        )
    write_db_outputs(country)


def write_db_outputs(country="US"):
    init_db()
    with db() as conn:
        rows_out = conn.execute(
            "SELECT ip, port, protocol, latency_ms, country, ok_count"
            " FROM alive_us ORDER BY latency_ms"
        ).fetchall()
        dead_out = conn.execute(
            "SELECT ip, port, fails, last_checked FROM dead_proxies"
            " ORDER BY last_checked DESC"
        ).fetchall()
    (DATA / "proxies_alive_us.json").write_text(
        json.dumps([{"ip": r[0], "port": r[1], "protocol": r[2],
                      "latency_ms": r[3], "country": r[4], "ok_count": r[5]}
                     for r in rows_out], indent=1),
        encoding="utf-8",
    )
    (DATA / "proxies_alive_us.txt").write_text(
        "".join(f"{r[0]}:{r[1]}\n" for r in rows_out), encoding="utf-8"
    )
    (DATA / "proxies_dead.txt").write_text(
        "".join(f"{r[0]}:{r[1]}\n" for r in dead_out), encoding="utf-8"
    )
    print(f"outputs: alive-US {len(rows_out)}, dead {len(dead_out)}")


def cmd_verify(path, workers, country="US"):
    """Re-verify a specific list right now. Used by the /grab API endpoint
    to serve only proxies that pass a live check at this moment."""
    init_db()
    rows = []
    seen = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.strip().split(":")
        if len(parts) == 3 and (parts[0], parts[1]) not in seen:
            seen.add((parts[0], parts[1]))
            rows.append((parts[0], int(parts[1]), parts[2]))
    print(f"verify: {len(rows)} proxies, {workers} workers", flush=True)
    results = []
    alive_rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for ip, port, ok, ms, cc in pool.map(http_check, rows):
            results.append((ms, cc, ip, port))
            if ok:
                alive_rows.append({"ip": ip, "port": port,
                                   "latency_ms": round(ms), "country": cc})
    apply_http_results(results)
    write_db_outputs(country)
    print(json.dumps(alive_rows))


def stats():
    init_db()
    with db() as conn:
        print(conn.execute("SELECT status, COUNT(*) FROM proxies GROUP BY status").fetchall())
        print("runs:", conn.execute(
            "SELECT stage, tested, alive, dead, started FROM runs ORDER BY id DESC LIMIT 5"
        ).fetchall())


# -- sync + recheck -----------------------------------------------------

def cmd_sync(pool_files):
    """Upsert the current pool into the DB. New rows start as 'unknown'."""
    init_db()
    seen = set()
    rows = []
    for pf in pool_files:
        p = Path(pf)
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        for r in data:
            key = (r["ip"], int(r["port"]))
            if key in seen:
                continue
            seen.add(key)
            rows.append((r["ip"], int(r["port"]), ",".join(r.get("protocols", ["auto"]))))
    with db() as conn:
        before = conn.execute("SELECT COUNT(*) FROM proxies").fetchone()[0]
        conn.executemany(
            "INSERT OR IGNORE INTO proxies (ip, port, protocol, status, last_checked)"
            " VALUES (?, ?, ?, 'unknown', '')",
            rows,
        )
        after = conn.execute("SELECT COUNT(*) FROM proxies").fetchone()[0]
    print(f"sync: pool {len(rows)} -> DB {before} -> {after} (+{after - before} new)")


def cmd_recheck(batch, retry_hours, alive_hours, workers):
    """Test new proxies, retry old failures, and re-verify alive ones
    so the alive list stays current."""
    init_db()
    with db() as conn:
        unknown = conn.execute(
            "SELECT ip, port FROM proxies WHERE status='unknown' LIMIT ?", (batch,)
        ).fetchall()
        retry = conn.execute(
            "SELECT ip, port FROM proxies WHERE status IN ('tcp-fail','http-fail','dead')"
            " AND last_checked <= datetime('now', ?) LIMIT ?",
            (f"-{retry_hours} hours", batch),
        ).fetchall()
        alive_due = conn.execute(
            "SELECT ip, port, COALESCE(protocol,'auto') FROM proxies"
            " WHERE status IN ('alive','alive-nonus')"
            " AND last_checked <= datetime('now', ?) LIMIT ?",
            (f"-{alive_hours} hours", batch),
        ).fetchall()
    print(f"recheck: {len(unknown)} new, {len(retry)} retry, {len(alive_due)} re-verify")
    if unknown or retry:
        stage_tcp(list(unknown) + list(retry), workers)
    if alive_due:
        stage_http("US", None, workers, rows=alive_due)
    # new TCP survivors go through HTTP right away
    with db() as conn:
        fresh = conn.execute(
            "SELECT ip, port, COALESCE(protocol,'auto') FROM proxies"
            " WHERE status='tcp-alive' LIMIT ?",
            (batch,),
        ).fetchall()
    if fresh:
        stage_http("US", None, workers, rows=fresh)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "stats"
    if "--db" in sys.argv:
        DB_PATH = Path(sys.argv[sys.argv.index("--db") + 1])

    def argval(flag, default):
        return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else default

    if cmd == "tcp":
        inp = argval("--input", str(DATA / "proxies_us_full.txt"))
        stage_tcp(load_input(inp), int(argval("--workers", 300)))
    elif cmd == "http":
        stage_http(argval("--country", "US"),
                   int(argval("--max", 0)) or None,
                   int(argval("--workers", 150)))
    elif cmd == "sync":
        cmd_sync([argval("--input", str(DATA / "proxies_all.json")),
                  str(DATA / "proxies_us_full.json")])
    elif cmd == "recheck":
        cmd_recheck(int(argval("--batch", 5000)),
                    int(argval("--retry-hours", 12)),
                    int(argval("--alive-hours", 24)),
                    int(argval("--workers", 200)))
    elif cmd == "verify":
        cmd_verify(argval("--file", str(DATA / "_grab.txt")),
                   int(argval("--workers", 100)),
                   argval("--country", "US"))
    else:
        stats()
