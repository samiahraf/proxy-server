#!/usr/bin/env python3
"""Free-proxy collector pipeline.

Fetches proxy lists from multiple source files, extracts ip:port pairs,
dedupes them, and writes per-list + combined output files.

Usage:
    python pipeline.py              # run all lists
    python pipeline.py us mix       # run specific lists only

Outputs:
    data/raw/<list>/...         raw downloads (untrusted - parse only)
    data/extracted/<list>.txt   protocol|ip|port|source per line
    data/proxies_<list>.json    deduped per list
    data/proxies_all.json       deduped across all lists

Stdlib only, no pip installs needed.
"""

import concurrent.futures
import ipaddress
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
SOURCES = {p.stem.removeprefix("sources_"): p
           for p in sorted(BASE.glob("sources_*.txt"))}

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) proxy-collector/2.0"}
TIMEOUT = 20
WORKERS = 12

# These repos haven't been updated in 28+ days, skip them
SKIP_REPOS = (
    "dinoz0rg/proxy-list",
    "VolkanSah/Auto-Proxy-Fetcher",
    "databay-labs/free-proxy-list",
)

IPPORT_RE = re.compile(
    r"(?:(https?|socks4a?|socks5h?)://)?\b(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})\b"
)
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


def load_sources(name):
    sources = []
    skipped = 0
    for line in SOURCES[name].read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("|")
        if len(parts) != 3:
            print(f"  [skip] malformed: {line[:60]}")
            continue
        if any(r in parts[2] for r in SKIP_REPOS):
            skipped += 1
            continue
        sources.append({"kind": parts[0], "protocol": parts[1], "url": parts[2]})
    if skipped:
        print(f"  [skip] {skipped} stale-repo sources")
    return sources


def fetch_one(list_name, source):
    url = source["url"]
    safe = re.sub(r"[^A-Za-z0-9]+", "_", url)[:90].strip("_")
    dest = DATA / "raw" / list_name / (safe + ".raw")
    entry = dict(source, file=str(dest.relative_to(DATA)))
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = resp.read(256 * 1024 * 1024)  # big lists, no truncation
        dest.write_bytes(data)
        entry.update(status="ok", bytes=len(data))
    except Exception as exc:
        # keep the old copy on error - a transient failure shouldn't wipe good data
        entry.update(status="error", error=f"{type(exc).__name__}: {exc}"[:200])
    return entry


def stage_fetch(list_name, sources):
    out_dir = DATA / "raw" / list_name
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for entry in pool.map(lambda s: fetch_one(list_name, s), sources):
            mark = "ok " if entry["status"] == "ok" else "ERR"
            detail = entry.get("bytes", 0) if entry["status"] == "ok" else entry.get("error", "")
            print(f"  [{mark}] {entry['url'][:70]}  {detail}")
            manifest.append(entry)
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    ok = sum(1 for e in manifest if e["status"] == "ok")
    print(f"fetch[{list_name}]: {ok}/{len(manifest)} ok")
    return manifest


def valid_pair(ip, port):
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
        return parse_lines(text, proto)  # some "json" endpoints serve plain text
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("data")
        if items is None:
            items = [data]  # single bare proxy object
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
        pair = None
        m = HTML_ROW_RE.search(body)
        if m:
            pair = valid_pair(m.group(1), m.group(2))
        else:
            m = HTML_IPPORT_CELL_RE.search(body)
            if m:
                pair = valid_pair(m.group(1), m.group(2))
        if not pair:
            continue
        pm = HTML_PROTO_RE.search(re.sub(r"<[^>]+>", " ", body))
        p = pm.group(1).lower() if pm else proto
        out.append((p, *pair))
    if not out:
        out = parse_lines(re.sub(r"<[^>]+>", " ", text), proto)
    return out


def stage_extract(list_name, manifest):
    lines_out = []
    ok_count = 0
    for entry in manifest:
        if entry["status"] != "ok":
            continue
        ok_count += 1
        path = DATA / entry["file"]
        if not path.exists():
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        kind, proto = entry["kind"], entry["protocol"]
        try:
            if kind in ("json", "geonode"):
                found = parse_json(raw, proto)
            elif kind == "html":
                found = parse_html(raw, proto)
            else:
                found = parse_lines(raw, proto)
        except Exception as exc:
            print(f"  [warn] parse failed {entry['url'][:60]}: {exc}")
            continue
        for p, ip, port in found:
            lines_out.append(f"{p}|{ip}|{port}|{entry['url']}")
    out = DATA / "extracted" / f"{list_name}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines_out) + ("\n" if lines_out else ""), encoding="utf-8")
    print(f"extract[{list_name}]: {len(lines_out)} entries from {ok_count} sources")
    return lines_out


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


def stage_dedupe(list_name, lines):
    rows = dedupe(lines)
    write_out(rows, DATA / f"proxies_{list_name}.json", DATA / f"proxies_{list_name}.txt")
    multi = sum(1 for r in rows if len(r["protocols"]) > 1)
    print(f"dedupe[{list_name}]: {len(rows)} unique ({multi} multi-protocol)")
    return rows


def main():
    t0 = time.time()
    wanted = sys.argv[1:] or list(SOURCES)
    unknown = [n for n in wanted if n not in SOURCES]
    if unknown:
        print(f"unknown list(s): {', '.join(unknown)}; available: {', '.join(SOURCES)}")
        return 2
    all_lines = []
    for name in wanted:
        sources = load_sources(name)
        print(f"== list '{name}': {len(sources)} sources ==")
        manifest = stage_fetch(name, sources)
        lines = stage_extract(name, manifest)
        stage_dedupe(name, lines)
        all_lines.extend(lines)
    if len(wanted) > 1:
        rows = dedupe(all_lines)
        write_out(rows, DATA / "proxies_all.json", DATA / "proxies_all.txt")
        print(f"dedupe[all]: {len(rows)} unique across {len(wanted)} lists")
    print(f"done in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
