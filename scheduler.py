#!/usr/bin/env python3
"""Cadence-aware scrape scheduler.

Each source gets re-scraped at its own update interval (learned from
data/source_update_freq.json). Sources with unknown intervals default to
3 hours. Run this every 15 minutes via Task Scheduler / cron and it only
fetches what's actually due.

Usage:
    python scheduler.py run [--force]    one pass (force = fetch everything)
    python scheduler.py status           show what's due next
"""

import concurrent.futures
import hashlib
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
STATE = DATA / "schedule_state.json"
FREQ = DATA / "source_update_freq.json"
SOURCES = {p.stem.removeprefix("sources_"): p for p in sorted(BASE.glob("sources_*.txt"))}

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) proxy-collector/2.0"}
TIMEOUT = 20
WORKERS = 12
DEFAULT_UNKNOWN_MIN = 180
MIN_INTERVAL_MIN = 15
STALE_MIN = 24 * 60

SKIP_REPOS = (
    "dinoz0rg/proxy-list",
    "VolkanSah/Auto-Proxy-Fetcher",
    "databay-labs/free-proxy-list",
)

IPPORT_RE = re.compile(r"(?:(https?|socks4a?|socks5h?)://)?\b(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})\b")
HTML_ROW_RE = re.compile(
    r"<td[^>]*>\s*(?:<[^>]+>\s*)*(\d{1,3}(?:\.\d{1,3}){3})\s*(?:<[^>]+>\s*)*</td>"
    r"\s*<td[^>]*>\s*(?:<[^>]+>\s*)*(\d{2,5})\s*(?:<[^>]+>\s*)*</td>",
    re.IGNORECASE,
)
HTML_IPPORT_CELL_RE = re.compile(
    r"<td[^>]*>\s*(?:<[^>]+>\s*)*(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})\s*(?:<[^>]+>\s*)*</td>",
    re.IGNORECASE,
)
HTML_PROTO_RE = re.compile(r"\b(socks5|socks4a|socks4|https?)\b", re.IGNORECASE)


def load_sources():
    out = {}
    for name, path in SOURCES.items():
        lst = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("|")
            if len(parts) != 3:
                continue
            if any(r in parts[2] for r in SKIP_REPOS):
                continue
            lst.append({"kind": parts[0], "protocol": parts[1], "url": parts[2]})
        out[name] = lst
    return out


_FREQ = None


def interval_minutes(url):
    global _FREQ
    if _FREQ is None:
        _FREQ = json.loads(FREQ.read_text()) if FREQ.exists() else {}
    info = _FREQ.get(url)
    if not info or info.get("category") in ("unknown", "unknown-api-err", "unknown-interval(lm)", None):
        return DEFAULT_UNKNOWN_MIN
    if info.get("category") == "stale(>7d)":
        return STALE_MIN
    gap = info.get("median_gap_hours")
    if gap is None:
        return DEFAULT_UNKNOWN_MIN
    return max(MIN_INTERVAL_MIN, int(gap * 60 + 0.999))


def fetch_one(list_name, source):
    url = source["url"]
    safe = re.sub(r"[^A-Za-z0-9]+", "_", url)[:90].strip("_")
    dest = DATA / "raw" / list_name / (safe + ".raw")
    entry = dict(source, file=str(dest.relative_to(DATA)))
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = resp.read(256 * 1024 * 1024)
        digest = hashlib.sha1(data).hexdigest()
        if dest.exists() and hashlib.sha1(dest.read_bytes()).hexdigest() == digest:
            entry.update(status="unchanged", bytes=len(data))
            return entry
        dest.write_bytes(data)
        entry.update(status="ok", bytes=len(data), sha1=digest)
    except Exception as exc:
        entry.update(status="error", error=f"{type(exc).__name__}: {exc}"[:150])
    return entry


def valid_pair(ip, port):
    import ipaddress
    try:
        addr = ipaddress.ip_address(ip)
        port = int(port)
    except (ValueError, TypeError):
        return None
    if addr.version != 4:
        return None
    if not (1 <= port <= 65535) or not addr.is_global:
        return None
    return addr, port


def parse_lines(text, proto):
    out = []
    for m in IPPORT_RE.finditer(text):
        scheme, ip, port = m.group(1), m.group(2), m.group(3)
        if scheme:
            p = scheme.replace("socks5h", "socks5").replace("socks4a", "socks4")
        else:
            p = proto
        pair = valid_pair(ip, port)
        if pair:
            out.append((p, *pair))
    return out


def parse_json(text, proto):
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return parse_lines(text, proto)
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("data")
        if items is None:
            items = [data]
    else:
        return parse_lines(text, proto)
    if not isinstance(items, list):
        items = [items]
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        ip = next((item.get(k) for k in ("ip", "ip_addr", "addr", "host") if item.get(k)), None)
        port = next((item.get(k) for k in ("port", "Port") if item.get(k) is not None), None)
        if not ip or port is None:
            continue
        pair = valid_pair(str(ip), str(port))
        if not pair:
            continue
        protos = item.get("protocols") or item.get("protocol") or proto
        if isinstance(protos, dict):
            protos = protos.get("protocol") or proto
        if isinstance(protos, list):
            protos = ",".join(
                str(p.get("protocol", p)) if isinstance(p, dict) else str(p)
                for p in protos
            ) or proto
        out.append((str(protos) or "http", *pair))
    return out


def parse_html(text, proto):
    out = []
    for row in re.finditer(r"<tr[^>]*>(.*?)</tr>", text, re.DOTALL):
        body = row.group(1).replace("&nbsp;", " ")
        m = HTML_ROW_RE.search(body)
        pair = valid_pair(m.group(1), m.group(2)) if m else None
        if not pair:
            m = HTML_IPPORT_CELL_RE.search(body)
            pair = valid_pair(m.group(1), m.group(2)) if m else None
        if not pair:
            continue
        pm = HTML_PROTO_RE.search(re.sub(r"<[^>]+>", " ", body))
        out.append((pm.group(1).lower() if pm else proto, *pair))
    if not out:
        out = parse_lines(re.sub(r"<[^>]+>", " ", text), proto)
    return out


def extract_source(entry):
    path = DATA / entry.get("file", "")
    if not entry.get("file") or not path.exists():
        return []
    raw = path.read_text(encoding="utf-8", errors="replace")
    kind, proto = entry["kind"], entry["protocol"]
    if kind in ("json", "geonode"):
        found = parse_json(raw, proto)
    elif kind == "html":
        found = parse_html(raw, proto)
    else:
        found = parse_lines(raw, proto)
    return [f"{p}|{ip}|{port}|{entry['url']}" for p, ip, port in found]


def dedupe(lines):
    merged = {}
    for line in lines:
        proto, ip, port, url = line.split("|", 3)
        key = f"{ip}:{port}"
        e = merged.setdefault(key, {"ip": ip, "port": int(port),
                                     "protocols": set(), "sources": set()})
        for pr in re.split(r"[,|]", proto):
            pr = pr.strip().lower()
            if pr and pr != "auto":
                e["protocols"].add(pr)
        e["sources"].add(url)
    return [
        {"ip": m["ip"], "port": m["port"],
         "protocols": sorted(m["protocols"]) or ["auto"],
         "sources": sorted(m["sources"])}
        for key in sorted(merged, key=lambda k: (merged[k]["ip"], merged[k]["port"]))
        for m in (merged[key],)
    ]


def write_out(rows, json_path, txt_path):
    json_path.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    with txt_path.open("w", encoding="utf-8") as fh:
        fh.writelines(f"{r['ip']}:{r['port']}\n" for r in rows)


def run_pass(force=False):
    sources = load_sources()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = time.time()
    due = {}
    for name, lst in sources.items():
        due[name] = [s for s in lst
                     if force or now - state.get(s["url"], 0) >= interval_minutes(s["url"]) * 60]
    total_due = sum(len(v) for v in due.values())
    total_all = sum(len(v) for v in sources.values())
    print(f"due: {total_due}/{total_all} sources " +
          " ".join(f"{n}:{len(v)}" for n, v in due.items() if v))
    if not total_due:
        print("nothing due - exiting")
        return

    for name, lst in due.items():
        if not lst:
            continue
        t0 = time.time()
        raw_dir = DATA / "raw" / name
        raw_dir.mkdir(parents=True, exist_ok=True)
        fetched = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for entry in pool.map(lambda s: fetch_one(name, s), lst):
                fetched.append(entry)
        ok = sum(1 for e in fetched if e["status"] in ("ok", "unchanged"))
        print(f"fetch[{name}]: {ok}/{len(fetched)} ({time.time() - t0:.0f}s)")

        # merge into the on-disk manifest
        mpath = raw_dir / "manifest.json"
        manifest = json.loads(mpath.read_text()) if mpath.exists() else []
        by_url = {e.get("url"): e for e in manifest}
        for e in fetched:
            by_url[e["url"]] = e
        manifest = list(by_url.values())
        mpath.write_text(json.dumps(manifest, indent=1), encoding="utf-8")

        # global dedupe across all lists
        all_lines = []
        seen_any = False
        for lname in SOURCES:
            lpath = DATA / "raw" / lname / "manifest.json"
            if not lpath.exists():
                continue
            for e in json.loads(lpath.read_text()):
                if e.get("status") in ("ok", "unchanged"):
                    seen_any = True
                    all_lines.extend(extract_source(e))
        if not seen_any:
            print("no manifests yet - keeping existing pool")
        else:
            rows = dedupe(all_lines)
            write_out(rows, DATA / "proxies_all.json", DATA / "proxies_all.txt")
            print(f"dedupe: {len(rows)} unique ({time.time() - t0:.0f}s)")
        for e in fetched:
            if e["status"] in ("ok", "unchanged"):
                state[e["url"]] = now
        STATE.write_text(json.dumps(state, indent=1))

        run_health_pass()


def run_health_pass():
    import subprocess
    cdb = str(DATA / "proxydb.sqlite")
    for cargs in (["sync"], ["recheck", "--batch", "10000", "--workers", "300"]):
        try:
            r = subprocess.run(
                [sys.executable, "-I", str(BASE / "checker.py"), *cargs, "--db", cdb],
                capture_output=True, text=True, timeout=1800,
            )
            if r.returncode != 0:
                print(f"  [warn] checker {' '.join(cargs)} exited {r.returncode}: "
                      f"{(r.stderr or r.stdout or '').strip()[:160]}")
        except subprocess.TimeoutExpired:
            print(f"  [warn] checker {' '.join(cargs)} timed out")
        except Exception as exc:
            print(f"  [warn] checker {' '.join(cargs)}: {exc}")


def status():
    sources = load_sources()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = time.time()
    buckets = {}
    for name, lst in sources.items():
        for s in lst:
            iv = interval_minutes(s["url"])
            left = iv * 60 - (now - state.get(s["url"], 0))
            cat = "DUE NOW" if left <= 0 else f"due in {int(left // 3600)}h{int(left % 3600 // 60):02d}m"
            buckets.setdefault(iv, []).append((name, s["url"], cat))
    print(f"{'interval':>9}  count  detail")
    for iv in sorted(buckets):
        lst = buckets[iv]
        due_n = sum(1 for _, _, c in lst if c == "DUE NOW")
        label = f"{iv // 60}h{iv % 60:02d}m" if iv >= 60 else f"{iv}m"
        print(f"{label:>9}  {len(lst):>5}  ({due_n} due)  e.g. {lst[0][1][:60]}")
    unknown = sum(1 for iv in buckets if iv == DEFAULT_UNKNOWN_MIN for _ in buckets[iv])
    print(f"\nunknown interval = {DEFAULT_UNKNOWN_MIN} min (default)")
    print(f"state file: {STATE}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        run_pass("--force" in sys.argv)
    elif cmd == "status":
        status()
    else:
        print(__doc__)
