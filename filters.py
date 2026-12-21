#!/usr/bin/env python3
"""Proxy pool filter CLI.

Lets you slice the deduped pool (data/proxies_all.json or similar) by
protocol, port, country provenance, source count, etc.

Examples:
    python filters.py --protocol http,socks5 --out-prefix http_s5
    python filters.py --port 8080,3128 --port-range 8000-9999
    python filters.py --min-sources 3 --min-protocols 2
    python filters.py --country us --protocol socks5 --sample 500
    python filters.py --source-contains monosans --exclude-port 80
"""

import argparse
import ipaddress
import json
import random
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"

# Markers that indicate a source is US-specific. Kept strict on purpose -
# bare "us" substrings match too many non-US repo paths.
US_MARK = re.compile(
    r"(countries?/US(?:/|\.|$)|by-country/US(?:/|\.|$)|country=us(?:&|$)"
    r"|countryCode=US(?:&|$)|united-states|United_States"
    r"|[-_]us\.txt(?:$|\?)|/US\.txt(?:$|\?)|us-proxy\.org)",
    re.I,
)
LOOSE = re.compile(r"TernuxPJ/ProxyPulse")
MAX_RANGE = 20000  # don't let someone ask for a million ports


def parse_ports(spec):
    """Returns (ports_set, error_msg). Empty set + no error = match nothing."""
    ports = set()
    for part in spec.split(","):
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


def main():
    ap = argparse.ArgumentParser(description="proxy pool filter")
    ap.add_argument("--input", default=str(DATA / "proxies_all.json"))
    ap.add_argument("--protocol", help="comma list: http,https,socks4,socks5,auto")
    ap.add_argument("--exclude-protocol", help="comma list to drop")
    ap.add_argument("--port", help="comma list / ranges: 8080,3128,8000-9999")
    ap.add_argument("--exclude-port", help="ports/ranges to drop")
    ap.add_argument("--country", help="us = only US-marker sources")
    ap.add_argument("--min-sources", type=int, help="seen in >= N sources")
    ap.add_argument("--min-protocols", type=int, help="supports >= N protocols")
    ap.add_argument("--protocol-set", help="exact protocol set, e.g. 'http,socks5'")
    ap.add_argument("--source-contains", help="provenance includes this substring")
    ap.add_argument("--exclude-source-contains", help="drop if provenance includes this")
    ap.add_argument("--ip-version", choices=["4"], help="(v4 only by construction)")
    ap.add_argument("--port-class", choices=["well-known", "registered", "dynamic"],
                    help="well-known<1024, registered 1024-49151, dynamic 49152+")
    ap.add_argument("--sample", type=int, help="random N proxies")
    ap.add_argument("--out-prefix", default="filtered")
    ap.add_argument("--format", choices=["txt", "json", "both"], default="both")
    args = ap.parse_args()

    rows = json.loads(Path(args.input).read_text(encoding="utf-8"))
    n0 = len(rows)

    want_p = {p.strip().lower() for p in args.protocol.split(",")} if args.protocol else None
    drop_p = {p.strip().lower() for p in args.exclude_protocol.split(",")} if args.exclude_protocol else None
    want_ports = drop_ports = None
    if args.port:
        want_ports, err = parse_ports(args.port)
        if err:
            print(f"--port: {err}")
            return 2
    if args.exclude_port:
        drop_ports, err = parse_ports(args.exclude_port)
        if err:
            print(f"--exclude-port: {err}")
            return 2
    want_set = {p.strip().lower() for p in args.protocol_set.split(",")} if args.protocol_set else None
    if args.country and args.country.lower() != "us":
        print(f"country '{args.country}' not supported (only 'us' via source provenance)")
        return 2

    def keep(r):
        protos = set(r["protocols"])
        if want_p and not (protos & want_p):
            return False
        if drop_p and (protos & drop_p):
            return False
        if want_set and protos != want_set:
            return False
        if want_ports is not None and r["port"] not in want_ports:
            return False
        if drop_ports is not None and r["port"] in drop_ports:
            return False
        if args.min_sources and len(r["sources"]) < args.min_sources:
            return False
        if args.min_protocols and len(protos) < args.min_protocols:
            return False
        if args.country:
            srcs = [s for s in r["sources"] if US_MARK.search(s) and not LOOSE.search(s)]
            if not srcs:
                return False
        if args.source_contains and not any(args.source_contains in s for s in r["sources"]):
            return False
        if args.exclude_source_contains and any(args.exclude_source_contains in s for s in r["sources"]):
            return False
        if args.port_class:
            lo, hi = {
                "well-known": (0, 1023),
                "registered": (1024, 49151),
                "dynamic": (49152, 65535),
            }[args.port_class]
            if not (lo <= r["port"] <= hi):
                return False
        try:
            ipaddress.ip_address(r["ip"])
        except ValueError:
            return False
        return True

    rows = [r for r in rows if keep(r)]
    if args.sample:
        random.shuffle(rows)
        rows = rows[:args.sample]

    jpath = DATA / f"proxies_{args.out_prefix}.json"
    tpath = DATA / f"proxies_{args.out_prefix}.txt"
    if args.format in ("json", "both"):
        jpath.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if args.format in ("txt", "both"):
        tpath.write_text("".join(f"{r['ip']}:{r['port']}\n" for r in rows), encoding="utf-8")

    pct = f"{100 * len(rows) / n0:.1f}%" if n0 else "n/a"
    print(f"input {n0} -> output {len(rows)} ({pct})")
    print(f"written: {tpath.name}" + (f", {jpath.name}" if args.format != "txt" else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
