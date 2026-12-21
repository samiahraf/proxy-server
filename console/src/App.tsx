/// <reference types="vite/client" />
import { useEffect, useState } from "react";
import Markdown from "react-markdown";
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  ArrowRight,
  BookOpen,
  Check,
  ChevronDown,
  CircleCheck,
  CircleX,
  Clock3,
  Copy,
  Database,
  Download,
  FileText,
  Globe2,
  Layers,
  LayoutDashboard,
  Menu,
  Moon,
  PanelLeft,
  RefreshCw,
  Search,
  Server,
  Settings,
  Sun,
  X,
  Zap,
} from "lucide-react";
import guide from "../USER_GUIDE.md?raw";
import readme from "../README.md?raw";
import "@fontsource-variable/inter";

const nav = [
  "Overview",
  "Proxy Pool",
  "Live Grab",
  "Sources",
  "Activity Log",
  "User Guide",
  "README",
  "Settings",
];
const icons = [
  LayoutDashboard,
  Database,
  Zap,
  Globe2,
  Activity,
  BookOpen,
  FileText,
  Settings,
];
const descriptions = [
  "Monitor your proxy network and pool health.",
  "Browse, filter and export your proxy inventory.",
  "Verify a batch of proxies in real time.",
  "Review feed schedules and refresh due sources.",
  "Track health checks and background jobs.",
  "",
  "",
  "Manage your server connection and appearance.",
];
const blue = "#316bff",
  green = "#10b981",
  colors = [blue, "#8858ed", "#12b99a", "#ffab32", "#6ea4c5"];
const protocols = ["HTTP", "HTTPS", "SOCKS4", "SOCKS5"];
const countries = ["US", "DE", "GB", "NL", "FR", "CA", "BR", "JP", "AU", "SG"];
const names = new Intl.DisplayNames(["en"], { type: "region" });
const fmt = (n: number) => n.toLocaleString("en-US");
const demo = {
  db_rows: 48296,
  alive_total: 32184,
  by_status: { dead: 16112 },
  sources_total: 528,
  alive_by_protocol: { http: 14483, https: 9012, socks4: 5150, socks5: 3539 },
  recent_runs: [
    ["HTTP", 3000, 2034, 966, Date.now() / 1000 - 120],
    ["TCP", 5000, 3638, 1362, Date.now() / 1000 - 720],
    ["HTTP", 2000, 1421, 579, Date.now() / 1000 - 1250],
  ],
};
const examples = Array.from({ length: 120 }, (_, i) => ({
  ip:
    ["192.0.2", "198.51.100", "203.0.113"][i % 3] +
    "." +
    (((i * 41) % 249) + 14 > 254 ? 12 : ((i * 41) % 249) + 14),
  port: [8080, 1080, 3128, 80, 443][i % 5],
  protocol: ["HTTP", "SOCKS5", "HTTPS", "HTTP", "SOCKS4"][i % 5],
  country: countries[i % 10],
  latency_ms: 42 + ((i * 46) % 294),
  last_checked: Date.now() / 1000 - 12 - i * 32,
}));
const samples = [
  26, 28, 27, 32, 30, 35, 36, 33, 34, 32, 37, 39, 38, 42, 39, 40, 36, 37, 34,
  38, 41, 40, 44, 46, 43, 44, 41, 43, 40, 42, 46, 47, 51, 48, 49, 45, 44, 46,
  42, 43, 47, 46, 50, 53, 50, 52, 48, 47, 48.296,
];
const alive = [
  12, 14, 13, 16, 15, 19, 17, 18, 15, 17, 21, 20, 22, 24, 21, 22, 19, 21, 18,
  19, 23, 22, 26, 25, 27, 24, 23, 25, 22, 24, 28, 27, 30, 28, 29, 26, 24, 25,
  22, 24, 26, 26, 30, 32, 29, 30, 28, 31, 32.184,
];
type Point = { time: number; values: number[] };
function path(data: number[], w: number, h: number, max: number, min = 0) {
  let y = (v: number) => h - ((v - min) * h) / (max - min || 1),
    step = w / (data.length - 1 || 1);
  return data
    .map((v, i) =>
      i
        ? `C${(i - 0.55) * step},${y(data[i - 1])} ${(i - 0.45) * step},${y(v)} ${i * step},${y(v)}`
        : `M0,${y(v)}`,
    )
    .join(" ");
}
function Line({
  values,
  color,
  id,
  w,
  h,
  max,
  min = 0,
}: {
  values: number[];
  color: string;
  id: string;
  w: number;
  h: number;
  max: number;
  min?: number;
}) {
  let d = path(values, w, h, max, min);
  return (
    <>
      <defs>
        <linearGradient id={id} x2="0" y2="1">
          <stop stopColor={color} stopOpacity=".21" />
          <stop offset="1" stopColor={color} stopOpacity=".008" />
        </linearGradient>
      </defs>
      <path d={`${d} L${w} ${h} H0Z`} fill={`url(#${id})`} />
      <path
        d={d}
        fill="none"
        stroke={color}
        strokeWidth={w > 200 ? 2.6 : 2}
        vectorEffect="non-scaling-stroke"
      />
    </>
  );
}
function Charts({
  stats,
  history,
  preview,
}: {
  stats: any;
  history: Point[];
  preview: boolean;
}) {
  const [range, setRange] = useState(24),
    [hover, setHover] = useState(-1);
  const labels = ["Total Proxies", "Alive Proxies", "Dead Proxies", "Sources"],
    tints = [blue, green, "#f45865", "#8959f6"],
    values = [
      stats.db_rows,
      stats.alive_total,
      stats.by_status.dead || 0,
      stats.sources_total,
    ];
  const data = preview
    ? [samples, alive].map((a) =>
        a.map(
          (v, i) =>
            1000 *
            (range === 24
              ? v
              : i === 48
                ? v
                : v * (0.8 + 0.17 * Math.sin(i * range))),
        ),
      )
    : [0, 1].map((i) =>
        history
          .filter((p) => p.time >= Date.now() - range * 3600000)
          .map((p) => p.values[i]),
      );
  const max = preview
    ? 60000
    : Math.max(4, Math.ceil(Math.max(...data[0]) / 4) * 4);
  const parts = Object.entries(
      stats.alive_by_protocol as Record<string, number>,
    ).sort((a, b) => b[1] - a[1]),
    sum = parts.reduce((a, b) => a + b[1], 0);
  let acc = 0;
  return (
    <>
      <div className="metrics">
        {labels.map((label, i) => {
          const Icon = [Database, CircleCheck, CircleX, Globe2][i],
            color = tints[i],
            series = preview
              ? [
                  [4, 7, 6, 10, 8, 9, 14, 12, 15, 13, 16, 21, 19, 22],
                  [3, 5, 4, 8, 6, 9, 8, 13, 11, 14, 12, 17, 16, 21],
                  [19, 17, 20, 15, 16, 13, 14, 9, 12, 8, 10, 5, 7, 3],
                  [3, 6, 5, 9, 7, 11, 10, 14, 12, 16, 15, 18, 17, 21],
                ][i]
              : history.slice(-20).map((p) => p.values[i]);
          const delta = preview
            ? [12.5, 8.2, -3.1, 4.6][i]
            : series[0]
              ? +((values[i] / series[0] - 1) * 100).toFixed(1)
              : 0;
          const Arrow = delta < 0 ? ArrowDownRight : ArrowUpRight;
          return (
            <section key={label} className="metric">
              <div className="flex items-center gap-2.5">
                <span
                  className="tile"
                  style={{ color, background: color + "19" }}
                >
                  <Icon size={18} />
                </span>
                {label}
              </div>
              <strong>{fmt(values[i])}</strong>
              <small>
                <b className={delta < 0 ? "negative" : ""}>
                  <Arrow size={13} />
                  {Math.abs(delta)}%
                </b>{" "}
                {preview ? "vs yesterday" : "this session"}
              </small>
              {series.length > 1 && (
                <svg
                  className="spark"
                  viewBox="0 0 112 46"
                  preserveAspectRatio="none"
                >
                  <Line
                    values={series}
                    color={color}
                    id={"s" + i}
                    w={112}
                    h={46}
                    max={Math.max(...series) + 1}
                    min={Math.min(...series) - 4}
                  />
                </svg>
              )}
            </section>
          );
        })}
      </div>
      <div className="charts">
        <section className="trend">
          <div className="row">
            <h2>Proxy Activity</h2>
            <label className="period">
              <select
                aria-label="Activity time range"
                value={range}
                onChange={(e) => setRange(+e.target.value)}
              >
                <option value="24">Last 24 hours</option>
                <option value="168">Last 7 days</option>
                <option value="720">Last 30 days</option>
              </select>
              <ChevronDown size={14} />
            </label>
          </div>
          <div className="keys">
            <span>
              <i style={{ background: blue }} />
              Total Proxies
            </span>
            <span>
              <i style={{ background: green }} />
              Alive Proxies
            </span>
          </div>
          {data[0].length < 2 ? (
            <p className="empty">Collecting session history…</p>
          ) : (
            <div
              className="plot"
              onMouseLeave={() => setHover(-1)}
              onMouseMove={(e) => {
                let box = e.currentTarget.getBoundingClientRect();
                setHover(
                  Math.round(
                    ((e.clientX - box.left) / box.width) * (data[0].length - 1),
                  ),
                );
              }}
            >
              {[4, 3, 2, 1, 0].map((n) => (
                <div
                  className="gridline"
                  style={{ top: `${100 - 25 * n}%` }}
                  key={n}
                >
                  <span>
                    {(max * n) / 4 >= 1000
                      ? +((max * n) / 4000).toFixed(1) + "k"
                      : (max * n) / 4}
                  </span>
                </div>
              ))}
              <svg viewBox="0 0 640 190" preserveAspectRatio="none">
                {data.map((a, i) => (
                  <Line
                    key={i}
                    values={a}
                    w={640}
                    h={190}
                    max={max}
                    id={"a" + i}
                    color={i ? green : blue}
                  />
                ))}
              </svg>
              <div className="axis">
                {Array.from({ length: 7 }, (_, i) => {
                  let start = preview
                      ? Date.now() - 3600000 * range
                      : Math.max(history[0].time, Date.now() - 3600000 * range),
                    d = new Date(start + ((Date.now() - start) * i) / 6);
                  return (
                    <span key={i}>
                      {i === 6
                        ? "Now"
                        : range === 24 || !preview
                          ? d.toTimeString().slice(0, 5)
                          : d.toLocaleDateString("en-US", {
                              month: "short",
                              day: "numeric",
                            })}
                    </span>
                  );
                })}
              </div>
              {hover >= 0 && data[0][hover] != null && (
                <div
                  className="tip"
                  style={{
                    left: `${Math.min(70, (hover * 100) / (data[0].length - 1))}%`,
                  }}
                >
                  Total: {fmt(Math.round(data[0][hover]))}
                  <br />
                  Alive: {fmt(Math.round(data[1][hover]))}
                </div>
              )}
            </div>
          )}
        </section>
        <section className="protocols">
          <h2>Protocol Distribution</h2>
          <div className="donut">
            <svg viewBox="0 0 120 120">
              <circle
                cx="60"
                cy="60"
                r="52"
                fill="none"
                stroke="var(--line)"
                strokeWidth="14"
              />
              {parts.map(([k, v], i) => {
                let size = (v / sum) * 100,
                  start = acc;
                acc += size;
                return (
                  <circle
                    key={k}
                    pathLength={100}
                    transform="rotate(-90 60 60)"
                    cx="60"
                    cy="60"
                    r="52"
                    fill="none"
                    stroke={colors[i % 5]}
                    strokeWidth="14"
                    strokeDasharray={`${Math.max(0.02, size - 0.5)} 100`}
                    strokeDashoffset={-start}
                  />
                );
              })}
            </svg>
            <strong>{fmt(sum)}</strong>
            <span>Assignments</span>
          </div>
          <div className="legend">
            {parts.map(([k, v], i) => (
              <span key={k} title={fmt(v)}>
                <i style={{ background: colors[i % 5] }} />
                {k.toUpperCase()}
                <b>{+((100 * v) / sum).toFixed(1)}%</b>
              </span>
            ))}
          </div>
        </section>
      </div>
    </>
  );
}
function download(content: string, name: string) {
  let link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([content], { type: "text/plain" }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}
const slug = (s: string) => s.toLowerCase().replace(/ /g, "-");
function App() {
  const [page, P] = useState(
      Math.max(
        0,
        nav.findIndex((n) => slug(n) === location.hash.slice(1)),
      ),
    ),
    [side, S] = useState(false),
    [dark, D] = useState(localStorage.theme === "dark"),
    [stats, T] = useState<any>(demo),
    [preview, M] = useState(true),
    [history, H] = useState<Point[]>([]),
    [key, K] = useState(""),
    [draft, F] = useState(""),
    [msg, N] = useState(""),
    [busy, B] = useState(false),
    [tick, R] = useState(0),
    [time, U] = useState(new Date()),
    [error, E] = useState("");
  const [rows, W] = useState<any[]>([]),
    [total, A] = useState(0),
    [sources, L] = useState<any[]>([]),
    [job, J] = useState<any>({}),
    [search, Q] = useState(""),
    [proto, V] = useState(""),
    [dead, Z] = useState(false),
    [offset, O] = useState(0),
    [quantity, G] = useState(10),
    [grabbed, Y] = useState(false),
    [working, I] = useState(false),
    [copied, C] = useState("");
  const go = (i: number) => {
    location.hash = slug(nav[i]);
    S(false);
  };
  useEffect(() => {
    const change = () => {
      P(
        Math.max(
          0,
          nav.findIndex((n) => slug(n) === location.hash.slice(1)),
        ),
      );
      Q("");
      V("");
      Z(false);
      O(0);
      Y(false);
      W([]);
      S(false);
      window.scrollTo(0, 0);
    };
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  useEffect(() => {
    if (msg) {
      let t = setTimeout(() => N(""), 3500);
      return () => clearTimeout(t);
    }
  }, [msg]);
  async function api(route: string, token = key) {
    const url = new URL(route, location.origin);
    if (token) url.searchParams.set("key", token);
    const post = route.startsWith("/action/");
    const res = await fetch(url, {
      method: post ? "POST" : "GET",
      cache: "no-store",
      signal: AbortSignal.timeout(
        post ? 10000 : route.startsWith("/api/grab") ? 310000 : 30000,
      ),
    });
    if (!res.ok)
      throw Error(
        res.status === 403
          ? "Access denied. Enter your server key in Settings."
          : post
            ? await res.text()
            : "Server unavailable",
      );
    if (post) return res.text();
    if (!res.headers.get("content-type")?.includes("json"))
      throw Error("No server found. Start console.py to connect.");
    return res.json();
  }
  async function refresh(manual = false, token = key) {
    if (manual) B(true);
    try {
      const s = await api("/api/stats", token);
      if (!s.by_status) throw Error("Invalid statistics");
      T(s);
      M(false);
      K(token);
      E("");
      H((h) => [
        ...h.slice(-2999),
        {
          time: Date.now(),
          values: [
            s.db_rows,
            s.alive_total,
            s.by_status.dead || 0,
            s.sources_total,
          ],
        },
      ]);
      if (manual) N("Server data updated");
    } catch (e: any) {
      const hosted = document.querySelector('meta[name="proxyfarm-server"]');
      if (!preview || hosted || e.message.includes("Access")) {
        const reason = e.message === 'Server unavailable' ? 'Server unavailable. Check database setup in README.' : e.message;
        E(reason + (preview ? ' Showing demo data.' : ' Showing the last snapshot.'));
      }
      if (manual) N(preview && !hosted && page !== 7 ? "Demo data refreshed" : e.message);
    } finally {
      U(new Date());
      R((t) => t + 1);
      if (manual) setTimeout(() => B(false), 450);
    }
  }
  useEffect(() => {
    refresh();
  }, []);
  useEffect(() => {
    if (!preview) {
      const t = setInterval(() => refresh(), 30000);
      return () => clearInterval(t);
    }
  }, [preview, key]);
  const filtered = examples.filter(
    (r) =>
      (r.ip.includes(search) || String(r.port).includes(search)) &&
      (dead || !proto || r.protocol === proto),
  );
  useEffect(() => {
    let valid = true;
    async function load() {
      try {
        if (page < 2) {
          const params = new URLSearchParams({
            country: "any",
            sort: "recent",
            limit: page ? "15" : "5",
            offset: String(offset),
            q: search,
            protocol: proto.toLowerCase(),
          });
          const res = preview
            ? {
                rows: filtered.slice(offset, offset + (page ? 15 : 5)),
                total: filtered.length,
              }
            : await api("/api/" + (dead ? "dead" : "alive") + "?" + params);
          if (valid) {
            W(res.rows);
            A(res.total);
          }
        }
        if (page === 3) {
          const s = preview
            ? Array.from({ length: 528 }, (_, i) => ({
                short: `feed-${i + 1}.example.org/proxies.txt`,
                list: ["mix", "web", "us"][i % 3],
                interval_min: [60, 180, 360][i % 3],
                due_in_min: i - 5,
              }))
            : await api("/api/sources");
          if (valid) L(s);
        }
        if (page === 4) {
          const j = preview
            ? {
                log: "[scheduler] Collection complete\n[checker] Checked 3,000 records\n[checker] Saved results",
              }
            : await api("/api/action");
          if (valid) J(j);
        }
      } catch (e: any) {
        if (valid) N(e.message);
      }
    }
    load();
    return () => {
      valid = false;
    };
  }, [tick, page, preview, offset, proto, search, dead]);
  async function action(name: string) {
    I(true);
    try {
      if (name === "grab") {
        const result = preview
          ? filtered.slice(0, quantity)
          : (
              await api(
                `/api/grab?country=any&n=${quantity}&protocol=${proto.toLowerCase()}`,
              )
            ).proxies;
        W(result);
        Y(true);
      } else {
        N(
          preview
            ? "Demo mode: no server job was started."
            : await api("/action/" + name),
        );
        if (!preview) go(4);
        R((t) => t + 1);
      }
    } catch (e: any) {
      N(e.message);
    } finally {
      I(false);
    }
  }
  const address = (r: any) => r.ip + ":" + r.port;
  const protocol = (
    <select
      aria-label="Protocol"
      value={proto}
      onChange={(e) => {
        V(e.target.value);
        O(0);
        Y(false);
      }}
    >
      <option value="">All protocols</option>
      {protocols.map((p) => (
        <option key={p}>{p}</option>
      ))}
    </select>
  );
  const exportBtn = (
    <button
      disabled={!rows.length}
      onClick={() => download(rows.map(address).join("\n"), "proxies.txt")}
    >
      <Download />
      Export
    </button>
  );
  const mode = error ? "Connection issue" : preview ? "Demo mode" : "Connected";
  return (
    <div className={`app ${dark ? "dark" : ""} ${side ? "toggle" : ""}`}>
      <div className="shade" onClick={() => S(false)} />
      <aside>
        <a className="brand" href="#overview" onClick={() => S(false)}>
          <Layers size={32} strokeWidth={2.7} />
          ProxyFarm
        </a>
        <nav>
          {nav.map((name, i) => {
            let Icon = icons[i];
            return (
              <div key={name}>
                {[0, 5].includes(i) && <h4>{i ? "Resources" : "Workspace"}</h4>}
                <a
                  className={page === i ? "active" : ""}
                  href={"#" + slug(name)}
                  onClick={() => S(false)}
                >
                  <Icon />
                  {name}
                </a>
              </div>
            );
          })}
        </nav>
        <div className="server">
          <div className="flex items-center gap-2">
            <Server size={17} />
            Proxy Server
          </div>
          <span>
            <i />
            {mode}
          </span>
          <svg viewBox="0 0 200 65" preserveAspectRatio="none">
            {Array.from({ length: 19 }, (_, i) => (
              <path
                key={i}
                d={`M-10 ${29 + i * 2} Q42 ${5 + i * 4} 95 ${39 + i} T215 ${3 + i * 3.5}`}
                fill="none"
                stroke="#478aff"
                strokeWidth=".7"
                opacity=".43"
              />
            ))}
          </svg>
        </div>
      </aside>
      <main>
        <header className="row">
          <div className="flex items-center gap-4">
            <button
              className="plain"
              aria-label="Toggle navigation"
              onClick={() => S(!side)}
            >
              {innerWidth < 900 ? <Menu /> : <PanelLeft />}
            </button>
            <em />
            <span className="crumb">Console</span>
            <span className="crumb">/</span>
            <b>{nav[page]}</b>
          </div>
          <div className="flex items-center gap-4">
            <span className="updated">
              <Clock3 size={15} />
              Updated {time.toLocaleTimeString("en-GB")}
            </span>
            <em />
            <button
              className="plain"
              aria-label="Change theme"
              onClick={() => {
                D(!dark);
                localStorage.theme = dark ? "light" : "dark";
              }}
            >
              {dark ? <Sun /> : <Moon />}
            </button>
            <button
              className="avatar"
              onClick={() => go(7)}
              aria-label="Account settings"
            >
              PF
            </button>
          </div>
        </header>
        <article>
          {error && (
            <button className="warning" onClick={() => go(7)}>
              {error}
            </button>
          )}
          {page !== 5 && page !== 6 && (
            <div className="row heading">
              <div>
                <h1>{nav[page]}</h1>
                <p>{descriptions[page]}</p>
              </div>
              <div className="flex gap-2.5">
                {page !== 2 && page !== 7 && (
                  <button onClick={() => refresh(true)} disabled={busy}>
                    <RefreshCw className={busy ? "spin" : ""} />
                    Refresh
                  </button>
                )}
                {page === 0 && (
                  <button className="primary" onClick={() => go(2)}>
                    <Zap />
                    Live Grab
                  </button>
                )}
                {page === 3 && (
                  <button
                    disabled={working}
                    className="primary"
                    onClick={() => action("rescrape")}
                  >
                    Run scheduler
                  </button>
                )}
                {page === 4 && (
                  <button
                    disabled={working || job.running}
                    className="primary"
                    onClick={() => action("check")}
                  >
                    Run check
                  </button>
                )}
              </div>
            </div>
          )}
          {page === 0 && (
            <Charts stats={stats} preview={preview} history={history} />
          )}
          {page === 2 && (
            <section className="controls">
              <label>
                Quantity
                <input
                  type="number"
                  min="1"
                  max="500"
                  value={quantity || ""}
                  onChange={(e) => {
                    G(+e.target.value);
                    Y(false);
                  }}
                />
              </label>
              <label>Protocol{protocol}</label>
              <button
                disabled={
                  working ||
                  quantity < 1 ||
                  quantity > 500 ||
                  !Number.isInteger(quantity)
                }
                className="primary"
                onClick={() => action("grab")}
              >
                <Zap />
                {working ? "Verifying…" : "Grab proxies"}
              </button>
              {preview && <p>Demo mode · Simulated results</p>}
            </section>
          )}
          {(page < 2 || (page === 2 && grabbed)) && (
            <section className="tablecard">
              <div className="row tablehead">
                {page === 0 ? (
                  <>
                    <h2>Recent Proxies</h2>
                    <button className="link" onClick={() => go(1)}>
                      View all <ArrowRight />
                    </button>
                  </>
                ) : page === 1 ? (
                  <>
                    <div className="flex gap-2 flex-wrap">
                      <select
                        value={dead ? "Dead" : "Alive"}
                        aria-label="Status"
                        onChange={(e) => {
                          Z(e.target.value === "Dead");
                          O(0);
                        }}
                      >
                        <option>Alive</option>
                        <option>Dead</option>
                      </select>
                      <input
                        placeholder="Search IP or port"
                        value={search}
                        onChange={(e) => {
                          Q(e.target.value);
                          O(0);
                        }}
                      />
                      {!dead && protocol}
                    </div>
                    {exportBtn}
                  </>
                ) : (
                  <>
                    <h2>{rows.length} results</h2>
                    {exportBtn}
                  </>
                )}
              </div>
              <div className="overflow-auto">
                <table>
                  <thead>
                    <tr>
                      {[
                        "IP Address",
                        "Port",
                        "Protocol",
                        "Country",
                        "Latency",
                        "Status",
                        page === 2 ? "" : "Last Checked",
                      ].map((s) => (
                        <th key={s}>{s}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r, i) => {
                      const cc = r.country || "",
                        code = r.protocol?.toUpperCase() || "—",
                        seconds = Math.max(
                          0,
                          Math.round(Date.now() / 1000 - r.last_checked),
                        );
                      return (
                        <tr key={i}>
                          <td>
                            <div className="flex items-center gap-2">
                              {r.ip}
                              <button
                                className="plain"
                                aria-label="Copy address"
                                onClick={async () => {
                                  try {
                                    await navigator.clipboard.writeText(
                                      address(r),
                                    );
                                    C(address(r));
                                    setTimeout(() => C(""), 1400);
                                  } catch {
                                    N("Clipboard unavailable. Export instead.");
                                  }
                                }}
                              >
                                {copied === address(r) ? <Check /> : <Copy />}
                              </button>
                            </div>
                          </td>
                          <td>{r.port}</td>
                          <td>
                            <b className={"badge p" + protocols.indexOf(code)}>
                              {code}
                            </b>
                          </td>
                          <td>
                            {/^[A-Za-z]{2}$/.test(cc) ? (
                              <>
                                <span
                                  className={"flag flag-" + cc.toLowerCase()}
                                >
                                  {countries.includes(cc)
                                    ? ""
                                    : String.fromCodePoint(
                                        ...Array.from(
                                          cc as string,
                                          (c) =>
                                            c.toUpperCase().charCodeAt(0) +
                                            127397,
                                        ),
                                      )}
                                </span>
                                {names.of(cc)}
                              </>
                            ) : (
                              cc || "—"
                            )}
                          </td>
                          <td>
                            {r.latency_ms != null ? r.latency_ms + " ms" : "—"}
                          </td>
                          <td>
                            <b className={"badge " + (dead ? "bad" : "good")}>
                              <i />
                              {r.status || (dead ? "Dead" : "Alive")}
                            </b>
                          </td>
                          <td>
                            {page === 2
                              ? ""
                              : !r.last_checked
                                ? "—"
                                : seconds < 60
                                  ? seconds + "s ago"
                                  : seconds < 3600
                                    ? Math.floor(seconds / 60) + "m ago"
                                    : new Date(
                                        r.last_checked * 1000,
                                      ).toLocaleString()}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {!rows.length && <p className="empty">No matching proxies.</p>}
              {page === 1 && (
                <div className="row tablehead">
                  {rows.length ? offset + 1 : 0}–{offset + rows.length} of{" "}
                  {fmt(total)}
                  <div className="flex gap-2">
                    <button disabled={!offset} onClick={() => O(offset - 15)}>
                      Previous
                    </button>
                    <button
                      disabled={offset + 15 >= total}
                      onClick={() => O(offset + 15)}
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </section>
          )}
          {page === 3 && (
            <section className="overflow-auto">
              <div className="controls">
                <Search />
                <input
                  placeholder="Search feeds"
                  value={search}
                  onChange={(e) => Q(e.target.value)}
                />
              </div>
              <table>
                <thead>
                  <tr>
                    <th>Source</th>
                    <th>List</th>
                    <th>Interval</th>
                    <th>Next refresh</th>
                  </tr>
                </thead>
                <tbody>
                  {sources
                    .filter((s) =>
                      s.short.toLowerCase().includes(search.toLowerCase()),
                    )
                    .map((s, i) => (
                      <tr key={i}>
                        <td title={s.url}>{s.short}</td>
                        <td>{s.list}</td>
                        <td>{s.interval_min} min</td>
                        <td>
                          {s.due_in_min <= 0 ? "Due" : s.due_in_min + " min"}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </section>
          )}
          {page === 4 && (
            <>
              <section className="overflow-auto">
                <h2 className="tablehead">Recent checks</h2>
                <table>
                  <thead>
                    <tr>
                      <th>Stage</th>
                      <th>Tested</th>
                      <th>Alive</th>
                      <th>Dead</th>
                      <th>Started</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stats.recent_runs.map((r: any[], i: number) => (
                      <tr key={i}>
                        {r.slice(0, 4).map((v, j) => (
                          <td key={j}>{v}</td>
                        ))}
                        <td>{new Date(r[4] * 1000).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
              <section className="doc">
                <h2>
                  {job.running ? job.name + " running" : "Latest job output"}
                </h2>
                <pre>{job.log || "No logs available."}</pre>
              </section>
            </>
          )}
          {[5, 6].includes(page) && (
            <section className="doc">
              <button
                className="float-right"
                onClick={() =>
                  download(
                    page === 5 ? guide : readme,
                    page === 5 ? "USER_GUIDE.md" : "README.md",
                  )
                }
              >
                <Download />
                Markdown
              </button>
              <Markdown>{page === 5 ? guide : readme}</Markdown>
            </section>
          )}
          {page === 7 && (
            <section className="doc">
              <h2>Proxy Server · {mode}</h2>
              <p>
                Connect to the Python dashboard at {location.origin}. Leave the
                key empty for a local server without authentication.
              </p>
              <div className="controls">
                <input
                  placeholder="Server key"
                  type="password"
                  value={draft}
                  onChange={(e) => F(e.target.value)}
                />
                <button
                  className="primary"
                  disabled={busy}
                  onClick={() => refresh(true, draft)}
                >
                  Connect
                </button>
              </div>
              <h2>Appearance</h2>
              <button
                onClick={() => {
                  localStorage.theme = dark ? "light" : "dark";
                  D(!dark);
                }}
              >
                {dark ? "Use light mode" : "Use dark mode"}
              </button>
            </section>
          )}
        </article>
      </main>
      {msg && (
        <button className="toast" onClick={() => N("")}>
          {msg}
          <X />
        </button>
      )}
    </div>
  );
}
export default App;
