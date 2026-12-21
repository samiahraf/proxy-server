#!/usr/bin/env python3
"""Web console - monitor and manage the proxy farm.

  python web.py --port 8901 [--db data/proxydb.sqlite] [--host 127.0.0.1] [--key secret]

Pages:  GET /                      dashboard (grab / pool / sources / activity)
API:    GET /api/stats             pool + DB + source counters, protocol/country mix
        GET /api/alive             filtered alive proxies (json, paged)
        GET /api/dead              dead proxies (json; format=txt for lines)
        GET /api/grab              select + live-verify now, return only passers
        GET /api/check?target=     verify a single ip:port[:proto] right now
        GET /api/sources           every source with interval + due countdown
        GET /api/runs              recent checker runs
        GET /api/action            running job + log tail
        GET /api/export            download current filter as txt/csv/json
Manage: POST /action/rescrape      scheduler.py run (background)
        POST /action/check         checker.py recheck (background)
Default bind 127.0.0.1; pass --host 0.0.0.0 --key to serve the network.
"""

import argparse
import csv
import io
import json
import sqlite3
import subprocess
import sys
import threading
import uuid
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
SKIP_REPOS = ("dinoz0rg/proxy-list", "VolkanSah/Auto-Proxy-Fetcher", "databay-labs/free-proxy-list")
SOURCES = {p.stem.removeprefix("sources_"): p for p in sorted(BASE.glob("sources_*.txt"))}
DB = DATA / "proxydb.sqlite"
FREQ = DATA / "source_update_freq.json"
STATE = DATA / "schedule_state.json"
API_KEY = None
JOBS = {}  # name -> (Popen, started_ts)
LOGDIR = DATA / "action_logs"
LOGDIR.mkdir(parents=True, exist_ok=True)
STARTED = time.time()
_MEMO = {}

DASHBOARD = r"""<!DOCTYPE html>
<html lang="en" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark light">
<title>proxyfarm console</title>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet">
<style>
:root{
 --bg:#09090B; --bg2:#0D0D10; --panel:#101014; --panel2:#15151A; --line:#1F1F26; --line2:#2A2A33;
 --ink:#E8E8E4; --dim:#8E8E86; --faint:#5A5A55;
 --ok:#6FD38B; --bad:#E0665F; --warn:#E3B55F; --info:#7FB2E5; --accent:#A8E05F; --accent-ink:#0A0A0A;
 --mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Consolas,monospace;
 --ui:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
 --r:4px; --shadow:0 1px 0 rgba(255,255,255,.02) inset;
}
html[data-theme=light]{
 --bg:#F6F6F3; --bg2:#FFFFFF; --panel:#FFFFFF; --panel2:#F2F2EE; --line:#E2E2DC; --line2:#CFCFC7;
 --ink:#17171A; --dim:#63635C; --faint:#92928A;
 --ok:#1F8A45; --bad:#C0352F; --warn:#9A6B06; --info:#2B6CA3; --accent:#4E7F12; --accent-ink:#FFFFFF;
 --shadow:0 1px 2px rgba(0,0,0,.04);
}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 var(--ui);
 -webkit-font-smoothing:antialiased;overflow-y:scroll}
body::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
 background:radial-gradient(900px 420px at 80% -10%,rgba(168,224,95,.06),transparent 70%)}
.mono{font-family:var(--mono)}
button,input,select{font:inherit;color:inherit}
a{color:var(--info);text-decoration:none} a:hover{text-decoration:underline}

/* ---------- header ---------- */
.top{position:sticky;top:0;z-index:40;background:color-mix(in srgb,var(--bg) 86%,transparent);
 backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.top .bar{max-width:1240px;margin:0 auto;padding:10px 18px;display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:9px;font-family:var(--mono);font-weight:700;letter-spacing:-.02em}
.logo{width:16px;height:16px;border-radius:3px;background:var(--accent);
 box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 18%,transparent)}
.brand small{font-weight:400;color:var(--faint);letter-spacing:.14em;font-size:10px;
 border:1px solid var(--line2);padding:1px 5px;border-radius:999px}
.hstat{display:flex;align-items:center;gap:7px;font-family:var(--mono);font-size:12.5px;color:var(--dim)}
.dot{width:7px;height:7px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 0 color-mix(in srgb,var(--ok) 60%,transparent);
 animation:pulse 2.4s infinite}
.dot.off{background:var(--bad);animation:none}
@keyframes pulse{0%{box-shadow:0 0 0 0 color-mix(in srgb,var(--ok) 55%,transparent)}
 70%{box-shadow:0 0 0 7px transparent}100%{box-shadow:0 0 0 0 transparent}}
.spacer{flex:1 1 auto}
.iconbtn{all:unset;cursor:pointer;width:30px;height:30px;display:grid;place-items:center;border-radius:var(--r);
 border:1px solid var(--line);color:var(--dim);font-family:var(--mono);font-size:13px;transition:.15s}
.iconbtn:hover{color:var(--ink);border-color:var(--line2);background:var(--panel2)}
.tabs{max-width:1240px;margin:0 auto;padding:0 10px;display:flex;gap:2px;overflow-x:auto;scrollbar-width:none}
.tabs::-webkit-scrollbar{display:none}
.tab{all:unset;cursor:pointer;padding:9px 14px;color:var(--dim);font-size:13px;white-space:nowrap;
 border-bottom:2px solid transparent;transition:.15s;display:flex;gap:7px;align-items:center}
.tab:hover{color:var(--ink)}
.tab.on{color:var(--ink);border-bottom-color:var(--accent)}
.tab .k{font-family:var(--mono);font-size:10px;color:var(--faint);border:1px solid var(--line);
 border-radius:3px;padding:0 4px}

/* ---------- layout ---------- */
main{max-width:1240px;margin:0 auto;padding:20px 18px 80px;position:relative;z-index:1}
.view{display:none;animation:in .22s ease}
.view.on{display:block}
@keyframes in{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:none}}
.grid{display:grid;gap:14px}
.g2{grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr))}
.split{grid-template-columns:minmax(0,1.15fr) minmax(0,.85fr)}
@media (max-width:880px){.split{grid-template-columns:1fr}}
.g3{grid-template-columns:repeat(auto-fit,minmax(230px,1fr))}
.cards{grid-template-columns:repeat(auto-fit,minmax(148px,1fr))}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--r);padding:14px 16px;box-shadow:var(--shadow)}
.card h2{margin:0 0 12px;font-size:12px;font-weight:500;letter-spacing:.1em;text-transform:uppercase;color:var(--faint);
 display:flex;align-items:center;gap:8px}
.card h2 .n{font-family:var(--mono);letter-spacing:0;text-transform:none;color:var(--dim)}
.kpi{position:relative;overflow:hidden}
.kpi .lbl{font-size:11px;letter-spacing:.09em;text-transform:uppercase;color:var(--faint)}
.kpi .val{font-family:var(--mono);font-size:25px;font-weight:500;line-height:1.25;margin-top:3px;
 font-variant-numeric:tabular-nums}
.kpi .sub{font-family:var(--mono);font-size:11.5px;color:var(--dim);margin-top:2px}
.kpi.ok .val{color:var(--ok)} .kpi.bad .val{color:var(--bad)} .kpi.warn .val{color:var(--warn)}
.kpi.acc .val{color:var(--accent)}

/* ---------- controls ---------- */
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.field{display:flex;flex-direction:column;gap:5px}
.field label{font-size:10.5px;letter-spacing:.09em;text-transform:uppercase;color:var(--faint)}
input,select{background:var(--bg2);border:1px solid var(--line);border-radius:var(--r);padding:7px 9px;
 font-family:var(--mono);font-size:13px;transition:.15s;min-width:0}
input:focus,select:focus{outline:none;border-color:var(--accent);
 box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 14%,transparent)}
input::placeholder{color:var(--faint)}
select{cursor:pointer;appearance:none;padding-right:26px;
 background-image:linear-gradient(45deg,transparent 50%,var(--dim) 50%),linear-gradient(135deg,var(--dim) 50%,transparent 50%);
 background-position:calc(100% - 14px) 14px,calc(100% - 9px) 14px;background-size:5px 5px;background-repeat:no-repeat}
.chip{all:unset;cursor:pointer;padding:6px 13px;border:1px solid var(--line);border-radius:999px;
 font-family:var(--mono);font-size:13px;color:var(--dim);transition:.15s}
.chip:hover{color:var(--ink);border-color:var(--line2)}
.chip.on{color:var(--accent-ink);background:var(--accent);border-color:var(--accent);font-weight:500}
.btn{all:unset;cursor:pointer;padding:9px 16px;border-radius:var(--r);border:1px solid var(--line2);
 color:var(--ink);font-size:13px;transition:.15s;text-align:center}
.btn:hover{border-color:var(--ink);background:var(--panel2)}
.btn.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-ink);font-weight:600}
.btn.primary:hover{filter:brightness(1.08)}
.btn.ghost{border-color:transparent;color:var(--dim);padding:7px 10px}
.btn.ghost:hover{color:var(--ink);background:var(--panel2)}
.btn.danger{color:var(--bad);border-color:color-mix(in srgb,var(--bad) 40%,transparent)}
.btn[disabled]{opacity:.5;cursor:not-allowed;filter:none}
.btn .k{font-family:var(--mono);font-size:10px;opacity:.6;margin-left:6px}

/* ---------- table ---------- */
.scroll{overflow-x:auto;margin:0 -16px;padding:0 16px}
table{width:100%;border-collapse:collapse;font-family:var(--mono);font-size:12.5px;
 font-variant-numeric:tabular-nums}
th{text-align:left;font-weight:500;color:var(--faint);font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;
 padding:6px 10px 6px 0;border-bottom:1px solid var(--line);white-space:nowrap}
th.s{cursor:pointer;user-select:none} th.s:hover{color:var(--ink)}
th.s[aria-sort]:after{content:" \2193";color:var(--accent)}
td{padding:7px 10px 7px 0;border-bottom:1px solid color-mix(in srgb,var(--line) 60%,transparent);white-space:nowrap}
tbody tr{transition:background .12s}
tbody tr:hover{background:var(--panel2)}
td.num{text-align:right;padding-right:14px}
.addr{color:var(--ink);cursor:copy}
.addr:hover{color:var(--accent)}
.tag{display:inline-block;padding:1px 6px;border-radius:3px;font-size:10.5px;letter-spacing:.04em;
 border:1px solid var(--line2);color:var(--dim)}
.tag.http{color:var(--info);border-color:color-mix(in srgb,var(--info) 35%,transparent)}
.tag.socks5{color:var(--accent);border-color:color-mix(in srgb,var(--accent) 35%,transparent)}
.tag.socks4{color:var(--warn);border-color:color-mix(in srgb,var(--warn) 35%,transparent)}
.lat{display:inline-flex;align-items:center;gap:7px}
.lat i{display:block;height:4px;border-radius:2px;background:var(--ok);min-width:2px}
.lat i.m{background:var(--warn)} .lat i.s{background:var(--bad)}
.bar{display:block;height:4px;border-radius:2px;background:var(--line);overflow:hidden;min-width:70px}
.bar>span{display:block;height:100%;background:var(--accent)}
.bar.due>span{background:var(--bad)}
.empty{color:var(--faint);font-family:var(--mono);font-size:12.5px;padding:18px 0;text-align:center}

/* ---------- misc ---------- */
.mix{display:flex;flex-direction:column;gap:9px;font-family:var(--mono);font-size:12px}
.mix .r{display:grid;grid-template-columns:78px 1fr 58px;gap:10px;align-items:center}
.mix .r span:last-child{text-align:right;color:var(--dim)}
pre.log{font-family:var(--mono);font-size:11.5px;line-height:1.75;background:var(--bg2);border:1px solid var(--line);
 border-radius:var(--r);padding:12px;margin:0;max-height:330px;overflow:auto;white-space:pre-wrap;word-break:break-word;
 color:var(--dim)}
.out{font-family:var(--mono);font-size:13px;line-height:2;min-height:44px}
.out .d{color:var(--dim)}
.sum{display:flex;gap:16px;flex-wrap:wrap;font-family:var(--mono);font-size:12px;color:var(--dim);
 border-top:1px solid var(--line);margin-top:12px;padding-top:10px}
.sum b{color:var(--ink);font-weight:500}
.hero{font-size:17px;font-weight:500;margin:0 0 14px;letter-spacing:-.01em}
.hint{color:var(--faint);font-size:12px;font-family:var(--mono)}
#toasts{position:fixed;right:14px;bottom:14px;z-index:90;display:flex;flex-direction:column;gap:8px;align-items:flex-end}
.toast{background:var(--panel);border:1px solid var(--line2);border-left:2px solid var(--accent);border-radius:var(--r);
 padding:9px 13px;font-family:var(--mono);font-size:12.5px;box-shadow:0 8px 24px rgba(0,0,0,.35);animation:in .18s ease}
.toast.bad{border-left-color:var(--bad)} .toast.ok{border-left-color:var(--ok)}
.gate{position:fixed;inset:0;z-index:100;display:none;place-items:center;background:rgba(0,0,0,.72);backdrop-filter:blur(3px)}
.gate.on{display:grid}
.gate .card{width:min(360px,92vw)}
@media (max-width:640px){
 main{padding:14px 12px 70px}
 .top .bar{padding:9px 12px;gap:10px}
 .kpi .val{font-size:21px}
 .scroll{margin:0 -12px;padding:0 12px}
 .hide-s{display:none}
}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style></head><body>

<header class="top">
 <div class="bar">
  <div class="brand"><span class="logo"></span>proxyfarm<small>CONSOLE</small></div>
  <div class="hstat"><i class="dot" id="h-dot"></i><b id="h-alive" class="mono">-</b> alive US</div>
  <div class="hstat hide-s">/ <span id="h-due">-</span> sources due</div>
  <div class="spacer"></div>
  <span class="hstat mono hide-s" id="h-clock"></span>
  <button class="iconbtn" id="b-reload" title="Refresh now (r)">&#x21bb;</button>
  <button class="iconbtn" id="b-theme" title="Toggle theme (t)">&#9681;</button>
 </div>
 <nav class="tabs">
  <button class="tab on" data-v="grab">Grab <span class="k">1</span></button>
  <button class="tab" data-v="pool">Pool <span class="k">2</span></button>
  <button class="tab" data-v="sources">Sources <span class="k">3</span></button>
  <button class="tab" data-v="activity">Activity <span class="k">4</span></button>
 </nav>
</header>

<main>
<!-- =============== GRAB =============== -->
<section class="view on" id="v-grab">
 <div class="grid split">
  <div class="card">
   <p class="hero">How many proxies?</p>
   <div class="row" style="margin-bottom:12px">
    <button class="chip" data-n="1">1</button><button class="chip" data-n="5">5</button>
    <button class="chip on" data-n="10">10</button><button class="chip" data-n="25">25</button>
    <button class="chip" data-n="50">50</button><button class="chip" data-n="100">100</button>
    <input id="g-n" placeholder="custom" style="width:88px">
   </div>
   <div class="row" style="margin-bottom:14px">
    <div class="field"><label>protocol</label><select id="g-proto">
     <option value="">any</option><option>http</option><option>https</option>
     <option>socks4</option><option>socks5</option></select></div>
    <div class="field"><label>country</label><select id="g-country">
     <option value="US">US</option><option value="any">any</option></select></div>
    <div class="field"><label>max latency ms</label><input id="g-lat" placeholder="any" style="width:96px"></div>
    <div class="field"><label>min ok</label><input id="g-ok" placeholder="0" style="width:72px"></div>
   </div>
   <div class="row">
    <button class="btn primary" id="b-grab">Get proxies<span class="k">&#9166;</span></button>
    <button class="btn ghost" id="b-copy">copy all</button>
    <button class="btn ghost" id="b-dl-txt">.txt</button>
    <button class="btn ghost" id="b-dl-csv">.csv</button>
    <button class="btn ghost" id="b-dl-json">.json</button>
   </div>
   <div class="out d" id="g-out" style="margin-top:16px">Every proxy is live-checked the moment you ask. Only the ones answering right now come back.</div>
   <div class="sum" id="g-sum" style="display:none">
    <span>requested <b id="s-req">0</b></span><span>selected <b id="s-sel">0</b></span>
    <span>verified <b id="s-ver" style="color:var(--ok)">0</b></span>
    <span>hit rate <b id="s-rate">0%</b></span><span>took <b id="s-took">0s</b></span>
   </div>
  </div>

  <div class="grid" style="gap:14px;align-content:start">
   <div class="card">
    <h2>Check one proxy</h2>
    <div class="row">
     <input id="c-target" placeholder="1.2.3.4:8080[:socks5]" style="flex:1 1 170px">
     <button class="btn" id="b-check">Test</button>
    </div>
    <div class="out d" id="c-out" style="margin-top:10px">Runs a real HTTP request through it and reports country + latency.</div>
   </div>
   <div class="card">
    <h2>Live pool</h2>
    <div class="grid cards" style="gap:10px">
     <div class="kpi ok"><div class="lbl">alive US</div><div class="val" id="k-alive">-</div></div>
     <div class="kpi"><div class="lbl">alive other</div><div class="val" id="k-nonus">-</div></div>
     <div class="kpi acc"><div class="lbl">tcp alive</div><div class="val" id="k-tcp">-</div></div>
     <div class="kpi bad"><div class="lbl">dead</div><div class="val" id="k-dead">-</div></div>
    </div>
   </div>
   <div class="card">
    <h2>Protocol mix <span class="n" id="mix-n"></span></h2>
    <div class="mix" id="mix-proto"><div class="empty">loading</div></div>
   </div>
  </div>
 </div>
</section>

<!-- =============== POOL =============== -->
<section class="view" id="v-pool">
 <div class="grid cards" style="margin-bottom:14px">
  <div class="card kpi acc"><div class="lbl">db rows</div><div class="val" id="k-db">-</div>
   <div class="sub" id="k-dbsub">tracked</div></div>
  <div class="card kpi"><div class="lbl">scraped pool</div><div class="val" id="k-pool">-</div>
   <div class="sub">proxies_all.txt</div></div>
  <div class="card kpi ok"><div class="lbl">alive US</div><div class="val" id="k-alive2">-</div>
   <div class="sub" id="k-yield">yield -</div></div>
  <div class="card kpi warn"><div class="lbl">unknown</div><div class="val" id="k-unknown">-</div>
   <div class="sub">never tested</div></div>
  <div class="card kpi bad"><div class="lbl">failing</div><div class="val" id="k-fail">-</div>
   <div class="sub">retry queue</div></div>
 </div>

 <div class="card">
  <h2>Browse <span class="n" id="p-count"></span></h2>
  <div class="row" style="margin-bottom:12px">
   <div class="field"><label>view</label><select id="p-view">
    <option value="alive">alive</option><option value="dead">dead</option></select></div>
   <div class="field"><label>search ip</label><input id="p-q" placeholder="45.* / 8080" style="width:130px"></div>
   <div class="field"><label>protocol</label><select id="p-proto">
    <option value="">any</option><option>http</option><option>https</option>
    <option>socks4</option><option>socks5</option></select></div>
   <div class="field"><label>country</label><select id="p-country">
    <option value="US">US</option><option value="any">any</option></select></div>
   <div class="field"><label>port</label><input id="p-port" placeholder="8080,3128,8000-9999" style="width:140px"></div>
   <div class="field"><label>max latency</label><input id="p-lat" placeholder="ms" style="width:76px"></div>
   <div class="field"><label>min ok</label><input id="p-ok" placeholder="0" style="width:68px"></div>
   <div class="field"><label>per page</label><select id="p-limit">
    <option>50</option><option selected>100</option><option>250</option><option>500</option></select></div>
   <div class="field"><label>&nbsp;</label><button class="btn" id="b-pfilter">Apply</button></div>
   <div class="field"><label>&nbsp;</label><button class="btn ghost" id="b-preset">Reset</button></div>
  </div>
  <div class="scroll"><table id="p-table">
   <thead><tr>
    <th class="s" data-sort="ip">proxy</th><th>protocol</th><th>country</th>
    <th class="s num" data-sort="latency" aria-sort="asc">latency</th>
    <th class="s num" data-sort="ok">ok</th><th class="num">fails</th><th>last checked</th><th></th>
   </tr></thead><tbody></tbody></table></div>
  <div class="row" style="margin-top:12px;justify-content:space-between">
   <span class="hint" id="p-range">-</span>
   <span class="row">
    <button class="btn ghost" id="b-prev">&#8592; prev</button>
    <button class="btn ghost" id="b-next">next &#8594;</button>
    <button class="btn ghost" id="b-pcopy">copy page</button>
    <button class="btn ghost" id="b-pexp-txt">export .txt</button>
    <button class="btn ghost" id="b-pexp-csv">export .csv</button>
   </span>
  </div>
 </div>

 <div class="grid g2" style="margin-top:14px">
  <div class="card"><h2>Top countries</h2><div class="mix" id="mix-country"><div class="empty">loading</div></div></div>
  <div class="card"><h2>Status breakdown</h2><div class="mix" id="mix-status"><div class="empty">loading</div></div></div>
 </div>
</section>

<!-- =============== SOURCES =============== -->
<section class="view" id="v-sources">
 <div class="grid cards" style="margin-bottom:14px">
  <div class="card kpi"><div class="lbl">sources</div><div class="val" id="k-src">-</div></div>
  <div class="card kpi bad"><div class="lbl">due now</div><div class="val" id="k-due">-</div></div>
  <div class="card kpi ok"><div class="lbl">next due in</div><div class="val" id="k-next">-</div></div>
  <div class="card kpi acc"><div class="lbl">lists</div><div class="val" id="k-lists">-</div></div>
 </div>
 <div class="card">
  <h2>Scrape schedule <span class="n" id="s-count"></span></h2>
  <div class="row" style="margin-bottom:12px">
   <input id="s-q" placeholder="filter host / repo" style="flex:1 1 200px">
   <span class="row" id="s-lists"></span>
   <button class="chip" id="s-dueonly">due only</button>
   <button class="btn" id="b-rescrape2">Run scrape pass</button>
  </div>
  <div class="scroll"><table id="s-table">
   <thead><tr><th class="s" data-sort="short">source</th><th>list</th>
    <th class="s num" data-sort="interval_min">interval</th>
    <th class="s num" data-sort="due_in_min" aria-sort="asc">due in</th>
    <th style="width:140px">progress</th></tr></thead><tbody></tbody></table></div>
 </div>
</section>

<!-- =============== ACTIVITY =============== -->
<section class="view" id="v-activity">
 <div class="grid g2">
  <div class="card">
   <h2>Actions <span class="n" id="a-state"></span></h2>
   <div class="row">
    <button class="btn primary" id="b-rescrape">Rescrape due sources</button>
    <button class="btn" id="b-recheck">Recheck health</button>
   </div>
   <p class="hint" style="margin:12px 0 0">rescrape = scheduler.py run (only sources past their interval).
recheck = checker.py recheck (new + retry + re-verify alive). One job at a time.</p>
   <div class="sum">
    <span>job <b id="a-job">idle</b></span><span>elapsed <b id="a-elapsed">-</b></span>
    <span>uptime <b id="a-uptime">-</b></span><span>db <b id="a-db">-</b></span>
   </div>
  </div>
  <div class="card">
   <h2>Recent checker runs</h2>
   <div class="scroll"><table id="r-table">
    <thead><tr><th>stage</th><th class="num">tested</th><th class="num">alive</th>
     <th class="num">dead</th><th style="width:110px">mix</th><th>started</th></tr></thead>
    <tbody></tbody></table></div>
  </div>
 </div>
 <div class="card" style="margin-top:14px">
  <h2>Job log <span class="n" id="l-name"></span>
   <span class="spacer"></span>
   <button class="btn ghost" id="b-logcopy" style="margin-left:auto">copy</button></h2>
  <pre class="log" id="a-log">idle</pre>
 </div>
</section>
</main>

<div id="toasts"></div>
<div class="gate" id="gate"><div class="card">
 <h2>API key required</h2>
 <div class="row"><input id="gate-key" placeholder="key" style="flex:1"><button class="btn primary" id="gate-go">Unlock</button></div>
 <p class="hint" style="margin:10px 0 0">Server was started with --key. The key is stored in this browser only.</p>
</div></div>

<script>
const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
let KEY=new URLSearchParams(location.search).get('key')||localStorage.getItem('pf_key')||'';
const qs=o=>Object.entries(o).filter(([,v])=>v!==''&&v!=null).map(([k,v])=>k+'='+encodeURIComponent(v)).join('&');
async function raw(path,opt){
 const u=path+(path.includes('?')?'&':'?')+'key='+encodeURIComponent(KEY);
 const r=await fetch(u,opt);
 if(r.status===403){$('#gate').classList.add('on');throw new Error('key');}
 if(!r.ok)throw new Error(await r.text()||r.status);
 return r;
}
const api=async(p,o)=>(await raw(p,o)).json();
const fmt=n=>n==null?'-':(+n).toLocaleString('en-US');
const pct=(a,b)=>b?Math.round(a/b*1000)/10+'%':'0%';
function dur(s){s=Math.max(0,Math.round(s));
 if(s<60)return s+'s'; if(s<3600)return Math.floor(s/60)+'m'+String(s%60).padStart(2,'0')+'s';
 if(s<86400)return Math.floor(s/3600)+'h'+String(Math.floor(s%3600/60)).padStart(2,'0')+'m';
 return Math.floor(s/86400)+'d'+Math.floor(s%86400/3600)+'h';}
function toast(msg,kind){
 const el=document.createElement('div');el.className='toast '+(kind||'');el.textContent=msg;
 $('#toasts').append(el);setTimeout(()=>{el.style.opacity=0;setTimeout(()=>el.remove(),250)},3200);}
async function copy(text,label){
 try{await navigator.clipboard.writeText(text)}
 catch(e){const t=document.createElement('textarea');t.value=text;document.body.append(t);t.select();
  document.execCommand('copy');t.remove();}
 toast((label||'copied')+' \u2713','ok');}
function download(name,text,type){
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([text],{type:type||'text/plain'}));a.download=name;a.click();
 setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function latCell(ms){
 if(ms==null)return '<span class="d">-</span>';
 const w=Math.max(2,Math.min(44,Math.round(ms/90))), c=ms<1200?'':ms<3500?'m':'s';
 return `<span class="lat"><i class="${c}" style="width:${w}px"></i>${Math.round(ms)}</span>`;}
const protoTag=p=>(p||'auto').split(',').slice(0,2).map(x=>
 `<span class="tag ${/socks5/.test(x)?'socks5':/socks4/.test(x)?'socks4':/http/.test(x)?'http':''}">${esc(x)}</span>`).join(' ');
function mixBars(el,obj,color){
 const rows=Object.entries(obj||{}).filter(([,v])=>v).sort((a,b)=>b[1]-a[1]).slice(0,8);
 const max=rows.length?rows[0][1]:1;
 el.innerHTML=rows.length?rows.map(([k,v])=>
  `<div class="r"><span>${esc(k||'?')}</span><span class="bar"><span style="width:${Math.max(2,v/max*100)}%${color?';background:'+color:''}"></span></span><span>${fmt(v)}</span></div>`
 ).join(''):'<div class="empty">no data</div>';}

/* ---------------- stats ---------------- */
let STATS={};
async function loadStats(){
 try{
  const s=await api('/api/stats');STATS=s;
  const st=s.by_status||{};
  const us=s.alive_us||0, other=(s.alive_total||0)-us, tcp=st['tcp-alive']||0,
        dead=st.dead||0, unk=st.unknown||0, fail=(st['tcp-fail']||0)+(st['http-fail']||0);
  $('#h-alive').textContent=fmt(us);
  $('#h-dot').classList.toggle('off',!s.alive_total);
  $('#h-due').textContent=fmt(s.sources_due);
  $('#k-alive').textContent=fmt(us);$('#k-alive2').textContent=fmt(us);
  $('#k-nonus').textContent=fmt(other);$('#k-tcp').textContent=fmt(tcp);
  $('#k-dead').textContent=fmt(dead);$('#k-unknown').textContent=fmt(unk);
  $('#k-fail').textContent=fmt(fail);
  $('#k-db').textContent=fmt(s.db_rows);$('#k-pool').textContent=fmt(s.pool_lines);
  $('#k-dbsub').textContent=pct(s.db_rows,s.pool_lines)+' of pool synced';
  $('#k-yield').textContent='yield '+pct(us,s.db_rows);
  $('#k-src').textContent=fmt(s.sources_total);$('#k-due').textContent=fmt(s.sources_due);
  $('#k-lists').textContent=fmt((s.lists||[]).length);
  $('#k-next').textContent=s.next_due_min==null?'-':(s.next_due_min<=0?'now':dur(s.next_due_min*60));
  $('#a-uptime').textContent=dur(s.uptime_s);$('#a-db').textContent=s.db_name;
  $('#mix-n').textContent=Object.keys(s.alive_by_protocol||{}).length+' kinds';
  mixBars($('#mix-proto'),s.alive_by_protocol);
  mixBars($('#mix-country'),s.alive_by_country,'var(--info)');
  mixBars($('#mix-status'),st,'var(--warn)');
  renderRuns(s.recent_runs||[]);
  $('#h-clock').textContent=new Date().toLocaleTimeString();
 }catch(e){if(e.message!=='key')toast('stats: '+e.message,'bad');}
}
function renderRuns(runs){
 const tb=$('#r-table tbody');
 tb.innerHTML=runs.length?runs.map(r=>{
  const [stage,tested,alive,dead,started]=r, tot=(alive||0)+(dead||0)||1;
  return `<tr><td>${esc(stage)}</td><td class="num">${fmt(tested)}</td>
   <td class="num" style="color:var(--ok)">${fmt(alive)}</td>
   <td class="num" style="color:var(--bad)">${fmt(dead)}</td>
   <td><span class="bar"><span style="width:${alive/tot*100}%;background:var(--ok)"></span></span></td>
   <td class="d">${esc(started)}</td></tr>`}).join('')
  :'<tr><td colspan="6" class="empty">no runs yet</td></tr>';
}

/* ---------------- grab ---------------- */
let N=10, LAST=[];
function setN(v){N=Math.min(500,Math.max(1,v));
 $$('#v-grab .chip').forEach(c=>c.classList.toggle('on',+c.dataset.n===N));}
function grabParams(){return{n:N,protocol:$('#g-proto').value,country:$('#g-country').value,
 max_latency:$('#g-lat').value.trim(),min_ok:$('#g-ok').value.trim()};}
async function grab(){
 const btn=$('#b-grab');btn.disabled=true;
 const t0=Date.now();let f=0;const fr=['\u2807','\u280B','\u280D','\u2819','\u2838','\u2834','\u2826','\u2807'];
 const sp=setInterval(()=>{$('#g-out').innerHTML=
  `<span class="d">${fr[f++%fr.length]} live-checking ${N} candidates&hellip; ${dur((Date.now()-t0)/1000)}</span>`},110);
 try{
  const j=await api('/api/grab?'+qs(grabParams()));
  clearInterval(sp);LAST=j.proxies||[];
  $('#g-sum').style.display='flex';
  $('#s-req').textContent=fmt(j.requested);$('#s-sel').textContent=fmt(j.selected);
  $('#s-ver').textContent=fmt(j.verified_alive);$('#s-rate').textContent=pct(j.verified_alive,j.selected);
  $('#s-took').textContent=dur((Date.now()-t0)/1000);
  $('#g-out').innerHTML=LAST.length?LAST.map(p=>
   `<span class="addr" data-c="${p.ip}:${p.port}">${p.ip}:${p.port}</span>`
   +`<span class="d">  ${esc(p.protocol||'auto')}  ${Math.round(p.latency_ms)}ms`
   +`${p.country?'  '+esc(p.country):''}</span>`).join('<br>')
   :'<span class="d">nothing answered right now \u2014 widen the filters or run a recheck</span>';
  if(LAST.length)toast(LAST.length+' verified alive','ok');
 }catch(e){clearInterval(sp);if(e.message!=='key')$('#g-out').innerHTML='<span style="color:var(--bad)">'+esc(e.message)+'</span>';}
 btn.disabled=false;
}
const lastLines=()=>LAST.map(p=>p.ip+':'+p.port).join('\n');
$('#b-grab').onclick=()=>{const v=parseInt($('#g-n').value);if(v)setN(v);grab()};
$$('#v-grab .chip').forEach(c=>c.onclick=()=>{$('#g-n').value='';setN(+c.dataset.n);grab()});
$('#g-n').onkeydown=e=>{if(e.key==='Enter'){const v=parseInt($('#g-n').value);if(v)setN(v);grab()}};
$('#g-n').oninput=()=>$$('#v-grab .chip').forEach(c=>c.classList.remove('on'));
$('#b-copy').onclick=()=>LAST.length?copy(lastLines(),LAST.length+' proxies copied'):toast('nothing to copy','bad');
$('#b-dl-txt').onclick=()=>LAST.length?download('proxies.txt',lastLines()):toast('nothing to export','bad');
$('#b-dl-json').onclick=()=>LAST.length?download('proxies.json',JSON.stringify(LAST,null,1),'application/json'):toast('nothing to export','bad');
$('#b-dl-csv').onclick=()=>LAST.length?download('proxies.csv',
 'ip,port,protocol,country,latency_ms\n'+LAST.map(p=>[p.ip,p.port,p.protocol||'',p.country||'',Math.round(p.latency_ms)].join(',')).join('\n'),'text/csv')
 :toast('nothing to export','bad');
document.body.addEventListener('click',e=>{const a=e.target.closest('.addr');if(a)copy(a.dataset.c,a.dataset.c)});

$('#b-check').onclick=async()=>{
 const t=$('#c-target').value.trim();if(!t)return toast('enter ip:port','bad');
 $('#c-out').innerHTML='<span class="d">testing&hellip;</span>';
 try{const j=await api('/api/check?'+qs({target:t}));
  $('#c-out').innerHTML=j.alive
   ?`<span style="color:var(--ok)">ALIVE</span><span class="d">  ${Math.round(j.latency_ms)}ms  ${esc(j.country||'?')}  via ${esc(j.protocol)}</span>`
   :`<span style="color:var(--bad)">DEAD</span><span class="d">  no answer through ${esc(j.protocol)}</span>`;
 }catch(e){if(e.message!=='key')$('#c-out').innerHTML='<span style="color:var(--bad)">'+esc(e.message)+'</span>'}};
$('#c-target').onkeydown=e=>{if(e.key==='Enter')$('#b-check').click()};

/* ---------------- pool ---------------- */
const P={offset:0,sort:'latency',rows:[],total:0};
function poolParams(){return{view:$('#p-view').value,q:$('#p-q').value.trim(),protocol:$('#p-proto').value,
 country:$('#p-country').value,port:$('#p-port').value.trim(),max_latency:$('#p-lat').value.trim(),
 min_ok:$('#p-ok').value.trim(),limit:$('#p-limit').value,offset:P.offset,sort:P.sort};}
async function loadPool(){
 const p=poolParams(), dead=p.view==='dead';
 const tb=$('#p-table tbody');tb.innerHTML='<tr><td colspan="8" class="empty">loading</td></tr>';
 try{
  const j=await api((dead?'/api/dead?':'/api/alive?')+qs(p));
  P.rows=j.rows;P.total=j.total;
  $('#p-count').textContent=fmt(j.total)+' rows';
  tb.innerHTML=j.rows.length?j.rows.map(r=>`<tr>
   <td class="addr" data-c="${r.ip}:${r.port}">${esc(r.ip)}:${r.port}</td>
   <td>${dead?'<span class="d">-</span>':protoTag(r.protocol)}</td>
   <td class="d">${esc(r.country||'-')}</td>
   <td class="num">${dead?'<span class="d">-</span>':latCell(r.latency_ms)}</td>
   <td class="num">${r.ok_count==null?'<span class="d">-</span>':fmt(r.ok_count)}</td>
   <td class="num" style="color:${r.fails?'var(--bad)':'inherit'}">${fmt(r.fails||0)}</td>
   <td class="d">${esc(r.last_checked||'-')}</td>
   <td><button class="btn ghost" data-test="${r.ip}:${r.port}:${(r.protocol||'auto').split(',')[0]}">test</button></td>
  </tr>`).join('') : '<tr><td colspan="8" class="empty">no matches</td></tr>';
  const from=j.total?P.offset+1:0;
  $('#p-range').textContent=`${fmt(from)}\u2013${fmt(P.offset+j.rows.length)} of ${fmt(j.total)}`;
  $('#b-prev').disabled=P.offset<=0;
  $('#b-next').disabled=P.offset+j.rows.length>=j.total;
 }catch(e){if(e.message!=='key')tb.innerHTML=`<tr><td colspan="8" class="empty">${esc(e.message)}</td></tr>`}
}
$('#b-pfilter').onclick=()=>{P.offset=0;loadPool()};
$('#b-preset').onclick=()=>{['p-q','p-port','p-lat','p-ok'].forEach(i=>$('#'+i).value='');
 $('#p-proto').value='';$('#p-country').value='US';$('#p-view').value='alive';P.offset=0;P.sort='latency';loadPool()};
$('#p-view').onchange=()=>{P.offset=0;loadPool()};
$$('#v-pool input').forEach(i=>i.onkeydown=e=>{if(e.key==='Enter'){P.offset=0;loadPool()}});
$('#b-prev').onclick=()=>{P.offset=Math.max(0,P.offset-(+$('#p-limit').value));loadPool()};
$('#b-next').onclick=()=>{P.offset+=+$('#p-limit').value;loadPool()};
$('#p-limit').onchange=()=>{P.offset=0;loadPool()};
$$('#p-table th.s').forEach(th=>th.onclick=()=>{
 P.sort=th.dataset.sort;P.offset=0;
 $$('#p-table th.s').forEach(o=>o.removeAttribute('aria-sort'));th.setAttribute('aria-sort','asc');loadPool()});
$('#b-pcopy').onclick=()=>P.rows.length?copy(P.rows.map(r=>r.ip+':'+r.port).join('\n'),P.rows.length+' rows copied'):toast('empty','bad');
$('#b-pexp-txt').onclick=()=>location.href='/api/export?'+qs({...poolParams(),limit:0,format:'txt',key:KEY});
$('#b-pexp-csv').onclick=()=>location.href='/api/export?'+qs({...poolParams(),limit:0,format:'csv',key:KEY});
$('#p-table').addEventListener('click',async e=>{
 const b=e.target.closest('[data-test]');if(!b)return;
 b.disabled=true;b.textContent='...';
 try{const j=await api('/api/check?'+qs({target:b.dataset.test}));
  b.textContent=j.alive?Math.round(j.latency_ms)+'ms':'dead';
  b.style.color=j.alive?'var(--ok)':'var(--bad)';
 }catch(err){b.textContent='err'}finally{b.disabled=false}});

/* ---------------- sources ---------------- */
const S={rows:[],sort:'due_in_min',list:'',due:false};
async function loadSources(){
 const tb=$('#s-table tbody');
 if(!S.rows.length)tb.innerHTML='<tr><td colspan="5" class="empty">loading</td></tr>';
 try{
  S.rows=await api('/api/sources');
  const lists=[...new Set(S.rows.map(r=>r.list))];
  if($('#s-lists').children.length!==lists.length+1)
   $('#s-lists').innerHTML=`<button class="chip on" data-list="">all</button>`
    +lists.map(l=>`<button class="chip" data-list="${esc(l)}">${esc(l)}</button>`).join('');
  $$('#s-lists .chip').forEach(c=>c.onclick=()=>{S.list=c.dataset.list;
   $$('#s-lists .chip').forEach(o=>o.classList.toggle('on',o===c));renderSources()});
  renderSources();
 }catch(e){if(e.message!=='key')tb.innerHTML=`<tr><td colspan="5" class="empty">${esc(e.message)}</td></tr>`}
}
function renderSources(){
 const q=$('#s-q').value.trim().toLowerCase();
 let rows=S.rows.filter(r=>(!S.list||r.list===S.list)&&(!S.due||r.due_in_min<=0)
  &&(!q||r.short.toLowerCase().includes(q)||r.url.toLowerCase().includes(q)));
 rows.sort((a,b)=>typeof a[S.sort]==='string'?a[S.sort].localeCompare(b[S.sort]):a[S.sort]-b[S.sort]);
 $('#s-count').textContent=fmt(rows.length)+' shown';
 $('#s-table tbody').innerHTML=rows.length?rows.slice(0,400).map(r=>{
  const done=Math.max(0,Math.min(100,(1-r.due_in_min/r.interval_min)*100));
  return `<tr><td><a href="${esc(r.url)}" target="_blank" rel="noreferrer noopener">${esc(r.short)}</a></td>
  <td><span class="tag">${esc(r.list)}</span></td>
  <td class="num d">${dur(r.interval_min*60)}</td>
  <td class="num" style="color:${r.due_in_min<=0?'var(--bad)':'inherit'}">${r.due_in_min<=0?'DUE':dur(r.due_in_min*60)}</td>
  <td><span class="bar${r.due_in_min<=0?' due':''}"><span style="width:${r.due_in_min<=0?100:done}%"></span></span></td></tr>`
 }).join('') : '<tr><td colspan="5" class="empty">no matches</td></tr>';
}
$('#s-q').oninput=renderSources;
$('#s-dueonly').onclick=()=>{S.due=!S.due;$('#s-dueonly').classList.toggle('on',S.due);renderSources()};
$$('#s-table th.s').forEach(th=>th.onclick=()=>{S.sort=th.dataset.sort;
 $$('#s-table th.s').forEach(o=>o.removeAttribute('aria-sort'));th.setAttribute('aria-sort','asc');renderSources()});

/* ---------------- activity ---------------- */
let logTimer=null;
async function loadAction(){
 try{
  const a=await api('/api/action');
  $('#a-state').textContent=a.running?'running':'idle';
  $('#a-job').textContent=a.name||'idle';
  $('#a-elapsed').textContent=a.elapsed_s?dur(a.elapsed_s):'-';
  $('#l-name').textContent=a.log_file||'';
  const pre=$('#a-log'), stick=pre.scrollTop+pre.clientHeight>=pre.scrollHeight-24;
  pre.textContent=a.log||'idle';
  if(stick)pre.scrollTop=pre.scrollHeight;
  $$('#b-rescrape,#b-recheck,#b-rescrape2').forEach(b=>b&&(b.disabled=a.running));
  if(a.running&&!logTimer)logTimer=setInterval(loadAction,2500);
  if(!a.running&&logTimer){clearInterval(logTimer);logTimer=null;loadStats()}
 }catch(e){}
}
async function act(path,label){
 try{
  const r=await raw(path,{method:'POST'});
  toast(label+': '+(await r.text()).split(',')[0],'ok');
  show('activity');loadAction();
 }catch(e){if(e.message!=='key')toast(e.message,'bad')}
}
$('#b-rescrape').onclick=()=>act('/action/rescrape','rescrape');
$('#b-rescrape2').onclick=()=>act('/action/rescrape','rescrape');
$('#b-recheck').onclick=()=>act('/action/check','recheck');
$('#b-logcopy').onclick=()=>copy($('#a-log').textContent,'log copied');

/* ---------------- shell ---------------- */
const loaders={grab:loadStats,pool:loadPool,sources:loadSources,activity:loadAction};
function show(v){
 $$('.view').forEach(s=>s.classList.toggle('on',s.id==='v-'+v));
 $$('.tab').forEach(t=>t.classList.toggle('on',t.dataset.v===v));
 history.replaceState(null,'','#'+v);
 (loaders[v]||(()=>{}))();
}
$$('.tab').forEach(t=>t.onclick=()=>show(t.dataset.v));
$('#b-reload').onclick=()=>{loadStats();show(location.hash.slice(1)||'grab');toast('refreshed')};
$('#b-theme').onclick=()=>{
 const next=document.documentElement.dataset.theme==='dark'?'light':'dark';
 document.documentElement.dataset.theme=next;localStorage.setItem('pf_theme',next)};
document.documentElement.dataset.theme=localStorage.getItem('pf_theme')||'dark';
$('#gate-go').onclick=()=>{KEY=$('#gate-key').value.trim();localStorage.setItem('pf_key',KEY);
 $('#gate').classList.remove('on');loadStats();show(location.hash.slice(1)||'grab')};
$('#gate-key').onkeydown=e=>{if(e.key==='Enter')$('#gate-go').click()};
document.addEventListener('keydown',e=>{
 if(/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)||e.metaKey||e.ctrlKey)return;
 const map={1:'grab',2:'pool',3:'sources',4:'activity'};
 if(map[e.key])return show(map[e.key]);
 if(e.key==='t')$('#b-theme').click();
 if(e.key==='r')$('#b-reload').click();
 if(e.key==='g'&&location.hash.slice(1)!=='pool')grab();
 if(e.key==='/'){e.preventDefault();($('#v-pool').classList.contains('on')?$('#p-q'):$('#s-q')).focus()}});
setN(10);
show(location.hash.slice(1)||'grab');
loadStats();loadAction();
setInterval(()=>{if(!document.hidden)loadStats()},20000);
setInterval(()=>{if(!document.hidden&&$('#v-sources').classList.contains('on'))loadSources()},60000);
</script></body></html>
"""


# ---------------------------------------------------------------- helpers

def memo_file(path, loader, default):
    """Cache a parsed file by mtime (sources/freq/pool are re-read every request otherwise)."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return default
    hit = _MEMO.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        value = loader(path)
    except Exception:
        value = default
    _MEMO[path] = (mtime, value)
    return value


def freq_map():
    return memo_file(FREQ, lambda p: json.loads(p.read_text(encoding="utf-8")), {})


def pool_lines():
    return memo_file(DATA / "proxies_all.txt",
                     lambda p: sum(1 for _ in p.open(encoding="utf-8", errors="replace")), 0)


def db_rows(sql, params=()):
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def qint(q, name, default=None):
    val = q.get(name, [""])[0].strip()
    try:
        return int(val) if val else default
    except ValueError:
        return default


MAX_PORT_RANGE = 20000


def parse_ports(spec):
    ports = set()
    for part in unquote(spec).split(","):
        part = part.strip()
        try:
            if "-" in part:
                a, b = (int(x) for x in part.split("-", 1))
                if b < a or b - a + 1 > MAX_PORT_RANGE:
                    continue                      # reversed or absurd range: skip it
                ports.update(range(a, b + 1))
            elif part:
                ports.add(int(part))
        except ValueError:
            continue
    return ports


def interval_minutes(url):
    info = freq_map().get(url)
    if not info or info.get("category") in ("unknown", "unknown-api-err", "unknown-interval(lm)", None):
        return 180
    if info.get("category") == "stale(>7d)":
        return 1440
    gap = info.get("median_gap_hours")
    if not gap:
        return 180
    return max(15, int(gap * 60 + 0.999))


def source_lines():
    """[(list, kind, protocol, url)] from every sources_*.txt, skip-list applied."""
    out = []
    for name, path in SOURCES.items():
        for line in memo_file(path, lambda p: p.read_text(encoding="utf-8").splitlines(), []):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("|")
            if len(parts) != 3 or any(s in parts[2] for s in SKIP_REPOS):
                continue
            out.append((name, parts[0], parts[1], parts[2]))
    return out


def short_name(url):
    seg = url.split("/")
    if len(seg) < 3:
        return url[:40]
    if "githubusercontent" in seg[2] or "github.com" in seg[2]:
        short = "/".join(seg[3:5]) if len(seg) > 4 else seg[2]
        if len(seg) > 6:
            short += " /" + "/".join(seg[-2:])[:34]
        return short
    return seg[2].replace("www.", "")


def sources_payload():
    state = memo_file(STATE, lambda p: json.loads(p.read_text(encoding="utf-8")), {})
    now = time.time()
    out = []
    for name, _kind, _proto, url in source_lines():
        iv = interval_minutes(url)
        last = state.get(url, 0)
        out.append({"url": url, "list": name, "short": short_name(url),
                    "interval_min": iv, "due_in_min": int(iv - (now - last) / 60)})
    out.sort(key=lambda r: r["due_in_min"])
    return out


_STATS_CACHE = (0.0, None)


def stats_payload():
    global _STATS_CACHE
    if time.time() - _STATS_CACHE[0] < 3 and _STATS_CACHE[1]:
        return _STATS_CACHE[1]
    by_status = dict(db_rows("SELECT status, COUNT(*) FROM proxies GROUP BY status"))
    protos = {}
    for proto, count in db_rows("SELECT COALESCE(protocol,'auto'), COUNT(*) FROM proxies"
                                " WHERE status IN ('alive','alive-nonus') GROUP BY 1"):
        for part in str(proto).split(","):
            part = part.strip().lower() or "auto"
            protos[part] = protos.get(part, 0) + count
    countries = dict(db_rows("SELECT COALESCE(country,'?'), COUNT(*) FROM proxies"
                             " WHERE status IN ('alive','alive-nonus') GROUP BY 1 ORDER BY 2 DESC LIMIT 12"))
    srcs = sources_payload()
    due = [s for s in srcs if s["due_in_min"] <= 0]
    payload = {
        "by_status": by_status,
        "alive_us": db_rows("SELECT COUNT(*) FROM proxies WHERE status='alive' AND country='US'")[0][0],
        "alive_total": (by_status.get("alive", 0) + by_status.get("alive-nonus", 0)),
        "alive_by_protocol": protos,
        "alive_by_country": countries,
        "recent_runs": db_rows("SELECT stage, tested, alive, dead, started FROM runs ORDER BY id DESC LIMIT 8"),
        "pool_file": "proxies_all.txt",
        "pool_lines": pool_lines(),
        "db_rows": db_rows("SELECT COUNT(*) FROM proxies")[0][0],
        "db_name": DB.name,
        "sources_total": len(srcs),
        "sources_due": len(due),
        "next_due_min": srcs[0]["due_in_min"] if srcs else None,
        "lists": sorted(SOURCES),
        "uptime_s": int(time.time() - STARTED),
        "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _STATS_CACHE = (time.time(), payload)
    return payload


SORTS = {"latency": "latency_ms ASC", "ok": "ok_count DESC", "ip": "ip ASC, port ASC",
         "port": "port ASC", "recent": "last_checked DESC", "random": "RANDOM()"}


def alive_filter(q):
    """Shared WHERE builder for /api/alive, /api/grab and /api/export."""
    country = (q.get("country", ["US"])[0] or "US").strip()
    where, params = [], []
    if country.lower() == "any":
        where.append("status IN ('alive','alive-nonus')")
    else:
        where += ["status='alive'", "country=?"]
        params.append(country.upper())
    proto = q.get("protocol", [""])[0].strip().lower()
    if proto:
        plist = [p.strip() for p in proto.split(",") if p.strip()]
        where.append("(" + " OR ".join("protocol LIKE ?" for _ in plist) + ")")
        params += [f"%{p}%" for p in plist]
    search = q.get("q", [""])[0].strip()
    if search:
        where.append("(ip LIKE ? OR CAST(port AS TEXT) LIKE ?)")
        params += [f"%{search}%", f"%{search}%"]
    ports = parse_ports(q["port"][0]) if q.get("port", [""])[0].strip() else None
    if ports:
        if len(ports) > 400:
            where.append("port BETWEEN ? AND ?")
            params += [min(ports), max(ports)]
        else:
            where.append("port IN (" + ",".join("?" * len(ports)) + ")")
            params += sorted(ports)
    for name, frag in (("max_latency", "latency_ms<=?"), ("min_ok", "ok_count>=?"),
                       ("port_min", "port>=?"), ("port_max", "port<=?")):
        val = qint(q, name)
        if val is not None:
            where.append(frag)
            params.append(val)
    return " AND ".join(where), params


def alive_payload(q, hard_limit=5000):
    where, params = alive_filter(q)
    total = db_rows(f"SELECT COUNT(*) FROM proxies WHERE {where}", params)[0][0]
    limit = qint(q, "limit", 100)
    offset = max(0, qint(q, "offset", 0) or 0)
    order = SORTS.get(q.get("sort", ["latency"])[0], SORTS["latency"])
    if limit in (0, None):
        limit = hard_limit
    limit = max(1, min(limit, hard_limit))
    rows = db_rows(
        "SELECT ip, port, COALESCE(protocol,'auto'), country, latency_ms, ok_count, fails, last_checked"
        f" FROM proxies WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", params + [limit, offset])
    return {"total": total, "limit": limit, "offset": offset, "sort": q.get("sort", ["latency"])[0],
            "rows": [{"ip": r[0], "port": r[1], "protocol": r[2], "country": r[3],
                      "latency_ms": r[4], "ok_count": r[5], "fails": r[6], "last_checked": r[7]}
                     for r in rows]}


def dead_payload(q, hard_limit=5000):
    where, params = ["status IN ('dead','tcp-fail','http-fail')"], []
    search = q.get("q", [""])[0].strip()
    if search:
        where.append("(ip LIKE ? OR CAST(port AS TEXT) LIKE ?)")
        params += [f"%{search}%", f"%{search}%"]
    ports = parse_ports(q["port"][0]) if q.get("port", [""])[0].strip() else None
    if ports and len(ports) <= 400:
        where.append("port IN (" + ",".join("?" * len(ports)) + ")")
        params += sorted(ports)
    clause = " AND ".join(where)
    total = db_rows(f"SELECT COUNT(*) FROM proxies WHERE {clause}", params)[0][0]
    limit = max(1, min(qint(q, "limit", 100) or hard_limit, hard_limit))
    offset = max(0, qint(q, "offset", 0) or 0)
    rows = db_rows(
        f"SELECT ip, port, fails, last_checked, status FROM proxies WHERE {clause}"
        " ORDER BY last_checked DESC LIMIT ? OFFSET ?", params + [limit, offset])
    return {"total": total, "limit": limit, "offset": offset,
            "rows": [{"ip": r[0], "port": r[1], "fails": r[2], "last_checked": r[3],
                      "country": None, "protocol": None, "latency_ms": None,
                      "ok_count": None, "status": r[4]} for r in rows]}


def verify_now(rows, workers=100, tmp_name=None):
    """Run checker.py verify on [(ip, port, proto)] and return the alive subset."""
    tmp = DATA / (tmp_name or f"_verify_{uuid.uuid4().hex}.txt")
    tmp.write_text("".join(f"{r[0]}:{r[1]}:{r[2]}\n" for r in rows), encoding="utf-8")
    out = subprocess.run(
        [sys.executable or "python", "-I", str(BASE / "checker.py"), "verify", "--file", str(tmp),
         "--db", str(DB), "--workers", str(workers)],
        capture_output=True, text=True, timeout=300)
    tmp.unlink(missing_ok=True)
    lines = [ln for ln in out.stdout.strip().splitlines() if ln.startswith("[")]
    if not lines:
        raise RuntimeError((out.stderr or out.stdout or "verify produced no output").strip()[-300:])
    protos = {(r[0], int(r[1])): r[2] for r in rows}
    alive = json.loads(lines[-1])
    for item in alive:
        item["protocol"] = protos.get((item["ip"], int(item["port"])), "auto")
    return alive


def action_payload():
    name, proc, started = None, None, 0
    for jname, (jproc, jstarted) in JOBS.items():
        if jproc.poll() is None:
            name, proc, started = jname, jproc, jstarted
            break
    logs = sorted(LOGDIR.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    tail, log_file = "", ""
    if logs:
        log_file = logs[0].name
        try:
            tail = logs[0].read_text(encoding="utf-8", errors="replace")[-6000:]
        except Exception:
            pass
    return {"running": proc is not None, "name": name,
            "pid": proc.pid if proc else None,
            "elapsed_s": int(time.time() - started) if proc else 0,
            "log_file": log_file, "log": tail}


JOB_LOCK = threading.Lock()


def start_job(name, cmd):
    with JOB_LOCK:
        for proc, _ in JOBS.values():
            if proc.poll() is None:
                return False, "another action is still running"
        logf = LOGDIR / f"{name}.log"
    with logf.open("w", encoding="utf-8") as fh:
        fh.write(f"[{time.strftime('%H:%M:%S')}] {' '.join(cmd)}\n")
        fh.flush()
        proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT)
        JOBS[name] = (proc, time.time())
    return True, f"started {name} (pid {proc.pid}), log: action_logs/{name}.log"


class Handler(BaseHTTPRequestHandler):
    server_version = "proxyfarm/2"

    def _send(self, code, body, ctype="text/plain; charset=utf-8", extra=()):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, val in extra:
            self.send_header(key, val)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, payload, code=200):
        self._send(code, json.dumps(payload), "application/json; charset=utf-8")

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        # the shell page carries no data, so it loads without a key and then
        # asks for one; every /api/* and /action/* stays key-protected
        if u.path == "/":
            self._send(200, DASHBOARD, "text/html; charset=utf-8", [("Cache-Control", "no-store")])
            return
        if API_KEY and q.get("key", [""])[0] != API_KEY:
            self._send(403, "invalid or missing key")
            return
        try:
            if u.path == "/api/stats":
                self._json(stats_payload())
            elif u.path == "/api/sources":
                self._json(sources_payload())
            elif u.path == "/api/runs":
                self._json(db_rows("SELECT stage, tested, alive, dead, started FROM runs"
                                   " ORDER BY id DESC LIMIT ?", (qint(q, "limit", 20),)))
            elif u.path in ("/api/alive", "/api/proxies"):
                self._json(alive_payload(q))
            elif u.path == "/api/dead":
                payload = dead_payload(q)
                if q.get("format", [""])[0] == "txt":
                    self._send(200, "".join(f"{r['ip']}:{r['port']}\n" for r in payload["rows"]))
                else:
                    self._json(payload)
            elif u.path == "/api/export":
                self._export(q)
            elif u.path == "/api/grab":
                self._grab(q)
            elif u.path == "/api/check":
                self._check(q)
            elif u.path == "/api/action":
                self._json(action_payload())
            elif u.path == "/favicon.ico":
                self._send(204, b"")
            else:
                self._send(404, "not found - see / for the console")
        except Exception as exc:
            self._send(500, f"error: {type(exc).__name__}: {exc}")

    def _export(self, q):
        view = q.get("view", ["alive"])[0]
        q = {**q, "limit": [str(qint(q, "limit", 0) or 0)]}
        payload = dead_payload(q, 50000) if view == "dead" else alive_payload(q, 50000)
        rows = payload["rows"]
        fmt = q.get("format", ["txt"])[0]
        stamp = time.strftime("%Y%m%d-%H%M")
        if fmt == "json":
            body, ctype, ext = json.dumps(rows, indent=1), "application/json", "json"
        elif fmt == "csv":
            cols = ["ip", "port", "protocol", "country", "latency_ms", "ok_count", "fails", "last_checked"]
            buf = io.StringIO()
            writer = csv.writer(buf, lineterminator="\n")
            writer.writerow(cols)
            writer.writerows([["" if r.get(c) is None else r.get(c) for c in cols] for r in rows])
            body, ctype, ext = buf.getvalue(), "text/csv", "csv"
        else:
            body = "".join(f"{r['ip']}:{r['port']}\n" for r in rows)
            ctype, ext = "text/plain", "txt"
        self._send(200, body, f"{ctype}; charset=utf-8",
                   [("Content-Disposition", f'attachment; filename="proxies-{view}-{stamp}.{ext}"')])

    def _grab(self, q):
        n = max(1, min(qint(q, "n", 10) or 10, 500))
        where, params = alive_filter(q)
        order = SORTS.get(q.get("sort", ["latency"])[0], SORTS["latency"])
        rows = db_rows("SELECT ip, port, COALESCE(protocol,'auto') FROM proxies"
                       f" WHERE {where} ORDER BY {order} LIMIT ?", params + [n])
        if not rows:
            self._json({"requested": n, "selected": 0, "verified_alive": 0, "proxies": []})
            return
        alive = verify_now(rows, workers=min(200, max(20, len(rows))))
        self._json({"requested": n, "selected": len(rows),
                    "verified_alive": len(alive), "proxies": alive})

    def _check(self, q):
        target = q.get("target", [""])[0].strip()
        parts = target.split(":")
        if len(parts) < 2 or not parts[1].strip().isdigit():
            self._send(400, "target must be ip:port[:protocol]")
            return
        proto = parts[2].strip().lower() if len(parts) > 2 and parts[2].strip() else "auto"
        row = (parts[0].strip(), int(parts[1]), proto)
        alive = verify_now([row], workers=4, tmp_name="_check.txt")
        if alive:
            self._json({"alive": True, **alive[0]})
        else:
            self._json({"alive": False, "ip": row[0], "port": row[1], "protocol": proto})

    def do_POST(self):
        u = urlparse(self.path)
        if API_KEY and parse_qs(u.query).get("key", [""])[0] != API_KEY:
            self._send(403, "invalid or missing key")
            return
        py = sys.executable or "python"
        if u.path == "/action/rescrape":
            ok, msg = start_job("rescrape", [py, "-I", str(BASE / "scheduler.py"), "run"])
        elif u.path == "/action/check":
            ok, msg = start_job("check", [py, "-I", str(BASE / "checker.py"), "recheck",
                                          "--batch", "3000", "--db", str(DB)])
        else:
            ok, msg = False, "unknown action"
        self._send(200 if ok else 409, msg)

    def log_message(self, *a):
        pass


def main():
    global API_KEY, DB
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8901)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--key")
    a = ap.parse_args()
    DB = Path(a.db)
    API_KEY = a.key
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"proxyfarm console on http://{a.host}:{a.port}  db={DB.name}"
          + ("  key=REQUIRED" if API_KEY else "  open (local only)"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
