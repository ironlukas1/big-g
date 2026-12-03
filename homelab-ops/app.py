"""homelab-ops: the only door the n8n bot has into max.

Allowlisted actions over HTTP (bearer token), nothing else: status, logs,
restart a container, free disk space, add a Brain task, search/request media.
Talks to Docker over the socket, to Prometheus/Alertmanager/Seerr over the
homelab network. Stdlib only.
"""
import datetime as dt
import http.client
import json
import os
import re
import socket
import tempfile
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

TOKEN = os.environ["OPS_TOKEN"]
TZ = ZoneInfo("Europe/Bratislava")
BRAIN = "/brain"
PROJECTS = f"{BRAIN}/Projects"
BACKUP_LOG = "/host/log/ppf-backup.log"
SEERR_SETTINGS = "/seerr/settings.json"
PROM = "http://prometheus:9090"
ALERTMANAGER = "http://alertmanager:9093"
SEERR = "http://seerr:5055"
# Stopped on purpose (AGENTS.md); not reported as broken.
IGNORE_STOPPED = {"jarvis-satellite"}
# Restarting these would cut off the bot's own reply.
NO_RESTART = {"n8n", "homelab-ops"}
# space:vN images are space's rollback points (AGENTS.md); never clean them up.
KEEP_IMAGE_PREFIXES = ("space:",)
CLEANUP_MIN_AGE_DAYS = 7


class UDSConnection(http.client.HTTPConnection):
    def __init__(self):
        super().__init__("localhost", timeout=120)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(120)
        self.sock.connect("/var/run/docker.sock")


def docker(method, path, raw=False):
    conn = UDSConnection()
    conn.request(method, path)
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    if resp.status >= 400:
        raise ValueError(f"docker {method} {path}: {resp.status} {body[:200]!r}")
    if raw:
        return body
    return json.loads(body) if body else None


def http_json(url, method="GET", data=None, headers=None):
    req = urllib.request.Request(url, method=method, headers=headers or {})
    if data is not None:
        req.data = json.dumps(data).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"null")


def prom(query):
    q = urllib.parse.urlencode({"query": query})
    return http_json(f"{PROM}/api/v1/query?{q}")["data"]["result"]


def now():
    return dt.datetime.now(TZ)


# ---------- read-only ----------

def status():
    out = {"time": now().isoformat(timespec="minutes")}
    disks = prom('100 * (1 - node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|nsfs|ramfs"}'
                 ' / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs|nsfs|ramfs"})')
    free = {(r["metric"]["instance"], r["metric"]["mountpoint"]): float(r["value"][1])
            for r in prom('node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|nsfs|ramfs"} / 1e9')}
    out["disks"] = sorted(
        ({"host": r["metric"]["instance"], "mount": r["metric"]["mountpoint"],
          "used_pct": round(float(r["value"][1]), 1),
          "free_gb": round(free.get((r["metric"]["instance"], r["metric"]["mountpoint"]), 0))}
         for r in disks), key=lambda d: -d["used_pct"])
    out["memory_used_pct"] = [{"host": r["metric"]["instance"], "pct": round(float(r["value"][1]), 1)}
                              for r in prom("100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)")]
    out["load5"] = [{"host": r["metric"]["instance"], "load": round(float(r["value"][1]), 2)}
                    for r in prom("node_load5")]
    out["targets_down"] = [r["metric"].get("job") + " " + r["metric"].get("instance", "")
                           for r in prom("up == 0")]
    out["alerts_firing"] = [{"name": a["labels"].get("alertname"), "severity": a["labels"].get("severity"),
                             "summary": a.get("annotations", {}).get("summary", ""),
                             "since": a.get("startsAt", "")[:16]}
                            for a in http_json(f"{ALERTMANAGER}/api/v2/alerts?active=true&silenced=false")]
    out["containers"] = container_problems()
    out["backup"] = backup_status()
    return out


def container_problems():
    running, bad, stopped = 0, [], []
    day_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat()
    for c in docker("GET", "/containers/json?all=1"):
        name = c["Names"][0].lstrip("/")
        state, st = c["State"], c["Status"]
        if state == "running" and "unhealthy" not in st:
            running += 1
            continue
        if name in IGNORE_STOPPED:
            continue
        if state in ("exited", "created"):
            # Docker restarts crashed unless-stopped/always containers itself, so an exited one was
            # usually stopped by hand; only a fresh non-zero exit counts as a crash.
            s = docker("GET", f"/containers/{c['Id']}/json")["State"]
            if s["ExitCode"] == 0 or s["FinishedAt"] < day_ago:
                stopped.append(name)
                continue
        bad.append({"name": name, "state": state, "status": st})
    return {"running": running, "problems": bad, "stopped": stopped}


def backup_status():
    try:
        with open(BACKUP_LOG, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 6000))
            lines = f.read().decode(errors="replace").splitlines()[1:]
    except OSError as e:
        return {"error": str(e)}
    errors = [l for l in lines[-40:] if re.search(r"error|fail|refus", l, re.I)]
    return {"last_lines": lines[-3:], "recent_errors": errors[-5:]}


def demux(raw):
    """Non-TTY docker logs are multiplexed: 8-byte header (stream, 0,0,0, big-endian size) per frame."""
    if not (raw[:1] in (b"\x01", b"\x02") and raw[1:4] == b"\x00\x00\x00"):
        return raw
    out, i = [], 0
    while i + 8 <= len(raw):
        size = int.from_bytes(raw[i + 4:i + 8], "big")
        out.append(raw[i + 8:i + 8 + size])
        i += 8 + size
    return b"".join(out)


def logs(name, lines):
    raw = docker("GET", f"/containers/{urllib.parse.quote(name)}/logs?stdout=1&stderr=1&timestamps=1&tail={lines}",
                 raw=True)
    return {"container": name, "logs": demux(raw).decode(errors="replace")[-12000:]}


# ---------- actions ----------

def restart(name):
    if name in NO_RESTART:
        raise ValueError(f"{name} is not restarted by the bot (it would cut off the bot itself)")
    if name == "homeassistant" and 7 <= now().hour < 22:
        raise ValueError("Home Assistant is only restarted between 22:00 and 07:00")
    docker("GET", f"/containers/{urllib.parse.quote(name)}/json")  # 404 -> clear error
    docker("POST", f"/containers/{urllib.parse.quote(name)}/restart?t=60")
    st = docker("GET", f"/containers/{urllib.parse.quote(name)}/json")["State"]
    return {"restarted": name, "state": st["Status"], "health": st.get("Health", {}).get("Status")}


def cleanup():
    in_use = {c["ImageID"] for c in docker("GET", "/containers/json?all=1")}
    cutoff = now().timestamp() - CLEANUP_MIN_AGE_DAYS * 86400
    removed, freed, kept = [], 0, 0
    for img in docker("GET", "/images/json"):
        tags = img.get("RepoTags") or []
        if img["Id"] in in_use or img["Created"] > cutoff:
            continue
        if any(t.startswith(KEEP_IMAGE_PREFIXES) for t in tags):
            kept += 1
            continue
        try:
            docker("DELETE", f"/images/{img['Id']}?noprune=0")
        except ValueError:
            continue  # still referenced by a child image or in use since we listed
        removed.append((tags or ["<none>"])[0])
        freed += img["Size"]
    cache = docker("POST", "/build/prune?" + urllib.parse.urlencode(
        {"filters": json.dumps({"until": [f"{CLEANUP_MIN_AGE_DAYS * 24}h"]})}))
    freed += (cache or {}).get("SpaceReclaimed", 0)
    return {"removed_images": removed, "kept_rollback_images": kept, "freed_gb": round(freed / 1e9, 2)}


def phone_push(text):
    """Phone notification through notify-bridge -> Home Assistant (respects HA's quiet hours rules)."""
    text = " ".join(str(text).split())[:500]
    if not text:
        raise ValueError("empty text")
    req = urllib.request.Request("http://notify-bridge:8099/notify", data=json.dumps({"text": f"Big G: {text}"}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return {"pushed": r.status == 200}


def cards():
    return sorted(f[:-3] for f in os.listdir(PROJECTS) if f.endswith(".md"))


def add_task(text, due=None, card="personal"):
    text = " ".join(str(text).split())
    if not text:
        raise ValueError("empty task")
    if card not in cards():
        raise ValueError(f"unknown card {card!r}; cards: {', '.join(cards())}")
    line = f"- [ ] {text}"
    if due:
        dt.date.fromisoformat(due)  # validates YYYY-MM-DD
        line += f" 📅 {due}"
    path = f"{PROJECTS}/{card}.md"
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    try:
        start = next(i for i, l in enumerate(lines) if l.strip() == "## Tasks")
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        lines.insert(end, line)
    except StopIteration:
        lines += ["", "## Tasks", line]
    fd, tmp = tempfile.mkstemp(dir=PROJECTS, prefix=".ops-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    return {"added": line, "card": card}


DUE = re.compile(r"📅 (\d{4}-\d{2}-\d{2})")


def due_tasks(days):
    """Open tasks with a due date up to `days` from today, overdue included."""
    until = (now().date() + dt.timedelta(days=days)).isoformat()
    out = []
    for card in cards():
        with open(f"{PROJECTS}/{card}.md", encoding="utf-8") as f:
            for line in f:
                m = DUE.search(line)
                if line.lstrip().startswith("- [ ]") and m and m.group(1) <= until:
                    out.append({"card": card, "due": m.group(1),
                                "task": DUE.sub("", line.strip()[6:]).strip()})
    return sorted(out, key=lambda t: t["due"])


def claude_queue(task):
    """Hand a task to Claude Code on max through the AI Inbox (Brain/tools/ai-dispatch.py runs it)."""
    task = " ".join(str(task).split())[:2000]
    if not task:
        raise ValueError("empty task")
    if task.startswith("["):
        task = "​" + task  # the dispatcher skips lines starting with '['
    # shortcut: plain append can lose the line if ai-dispatch rewrites the inbox in the same
    # millisecond; fine at one task a minute, use a lock file if it ever gets busy.
    with open(f"{BRAIN}/AI-Inbox.md", "a+", encoding="utf-8") as f:
        f.seek(0, 2)
        if f.tell():
            f.seek(f.tell() - 1)
            if f.read(1) != "\n":
                f.write("\n")
        f.write(f"- [ ] {task}\n")
    return {"queued": task, "note": "Claude starts on it within about a minute"}


AI_LINK = re.compile(r"\[\[Brain/AI/(A-\d{6}-[0-9a-f]{4})\]\]")
STATE = "/state/reported.json"
FINAL = ("done", "needs-you", "failed")


def claude_news():
    """Claude tasks that reached done/needs-you/failed since the last call (each reported once)."""
    try:
        seen = set(json.load(open(STATE)))
    except (OSError, ValueError):
        seen = None  # first run: mark everything as already reported, don't flood
    fresh = [t for t in claude_tasks(20) if t.get("id") and t["status"] in FINAL]
    new = [t for t in fresh if seen is not None and f"{t['id']}:{t['status']}" not in seen]
    keys = (seen or set()) | {f"{t['id']}:{t['status']}" for t in fresh}
    with open(STATE + ".tmp", "w") as f:
        json.dump(sorted(keys)[-500:], f)
    os.replace(STATE + ".tmp", STATE)
    return new


# Checklist notes in the Brain (watchlist, research queue): "- [ ] item (added date)", ticked when done.
LISTS = {
    "watch": ("Big-G-watchlist.md", "# Big G watchlist\n\n> Things Big G checks a few times a day and messages you about.\n"
                                    "> Add a line `- [ ] what to watch` here, or just tell Big G. Ticked = done.\n"),
    "research": ("Big-G-research.md", "# Big G research queue\n\n> Topics Big G researches overnight and saves to Drive.\n"
                                      "> Add a line `- [ ] topic` here, or just tell Big G. Ticked = done, with the file name.\n"),
    "opps": ("Big-G-opportunities.md", "# Big G opportunities\n\n> Jobs, competitions, events and courses Big G found for you.\n"
                                       "> He checks this list so nothing is suggested twice. Ticked = applied, done or skipped.\n"),
}


def list_open(kind):
    try:
        lines = open(f"{BRAIN}/{LISTS[kind][0]}", encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return []
    return [l.strip()[6:] for l in lines if l.strip().startswith("- [ ] ")]


def list_add(kind, text):
    text = " ".join(str(text).split())[:500]
    if not text:
        raise ValueError("empty item")
    name, header = LISTS[kind]
    path = f"{BRAIN}/{name}"
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(header)
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"- [ ] {text} (added {now().date()})\n")
    return {"added": text}


def list_close(kind, text, note=""):
    path = f"{BRAIN}/{LISTS[kind][0]}"
    lines = open(path, encoding="utf-8").read().split("\n")
    for i, l in enumerate(lines):
        if l.strip() == f"- [ ] {text}":
            note = " ".join(str(note).split())[:300]
            lines[i] = l.replace("- [ ] ", "- [x] ", 1) + f" ✅ {now().date()}" + (f" {note}" if note else "")
            write_text(path, "\n".join(lines))
            return {"closed": text}
    raise ValueError(f"no open item {text!r}; open: {list_open(kind)}")


def write_text(path, text):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)


def watches():
    return list_open("watch")


def add_watch(text):
    return {"watching": list_add("watch", text)["added"]}


def close_watch(text, note=""):
    return list_close("watch", text, note)


# ---------- journal, state of the user, ping budget ----------
STATE_NOTE = "Big-G-state.md"
PING_MAX = 3  # proactive 'normal' pings per day; 'high' (urgent, or asked for) and 'log' (briefings) are always allowed
PINGS = "/state/pings.json"


def journal_add(text):
    text = str(text).strip()[:4000]
    if not text:
        raise ValueError("empty entry")
    d, path = now(), f"{BRAIN}/Journal/{now().date()}.md"
    os.makedirs(f"{BRAIN}/Journal", exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write(f"# Journal {d.date()} ({d.strftime('%A')})\n\n")
        f.write(f"- {d.strftime('%H:%M')} {text}\n")
    return {"saved": str(d.date())}


def journal_read(date):
    dt.date.fromisoformat(date)
    try:
        return {"date": date, "text": open(f"{BRAIN}/Journal/{date}.md", encoding="utf-8").read()[:8000]}
    except FileNotFoundError:
        return {"date": date, "text": None}


def state_get():
    try:
        return {"text": open(f"{BRAIN}/{STATE_NOTE}", encoding="utf-8").read()}
    except FileNotFoundError:
        return {"text": ""}


def state_put(text):
    text = str(text).strip()
    if not text or len(text) > 20000:
        raise ValueError("state note must be 1-20000 characters")
    write_text(f"{BRAIN}/{STATE_NOTE}", text + "\n")
    return {"saved": len(text)}


def _pings():
    try:
        return json.load(open(PINGS))
    except (OSError, ValueError):
        return {}


def told_recently(data=None):
    """What Big G already told the user today and the two days before, so no run repeats another."""
    data = _pings() if data is None else data
    return [f"{d} {line}" for d in sorted(data)[-3:] for line in data[d]["log"]][-60:]


def ping_request(priority, reason):
    if priority not in ("normal", "high", "log"):
        raise ValueError("priority must be normal, high or log")
    data, today = _pings(), str(now().date())
    day = data.get(today, {"normal": 0, "log": []})
    allowed = priority != "normal" or day["normal"] < PING_MAX
    if allowed:
        day["normal"] += priority == "normal"
        day["log"].append(f"{now().strftime('%H:%M')} {priority}: {' '.join(str(reason).split())[:300]}")
    data[today] = day
    data = {d: data[d] for d in sorted(data)[-3:]}
    with open(PINGS + ".tmp", "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(PINGS + ".tmp", PINGS)
    return {"allowed": allowed, "normal_used": day["normal"], "normal_max": PING_MAX, "told_recently": told_recently(data)}


# ---------- prices ----------
PRICES = "/state/prices.json"


def _prices():
    try:
        return json.load(open(PRICES))
    except (OSError, ValueError):
        return {}


def _prices_save(p):
    with open(PRICES + ".tmp", "w") as f:
        json.dump(p, f, ensure_ascii=False)
    os.replace(PRICES + ".tmp", PRICES)


def price_track(url, name, target):
    if not re.match(r"^https://[\w.-]+\.[a-z]{2,}/", url or ""):
        raise ValueError("url must be a public https product page")
    p = _prices()
    p.setdefault(url, {"history": []}).update(name=" ".join(str(name).split())[:120],
                                              target=float(target) if target not in (None, "", 0, "0") else None)
    _prices_save(p)
    return {"tracking": url, "name": p[url]["name"], "target": p[url]["target"]}


def price_untrack(url):
    p = _prices()
    if p.pop(url, None) is None:
        raise ValueError("not tracked")
    _prices_save(p)
    return {"untracked": url}


def price_record(url, price):
    p = _prices()
    if url not in p:
        raise ValueError("not tracked; track it first")
    price, today = round(float(price), 2), str(now().date())
    hist = [h for h in p[url]["history"] if h[0] != today] + [[today, price]]
    p[url]["history"] = hist[-365:]
    _prices_save(p)
    since = str(now().date() - dt.timedelta(days=30))
    before = [h[1] for h in hist[:-1] if h[0] >= since]
    target = p[url].get("target")
    return {"name": p[url]["name"], "price": price, "low_30d_before": min(before) if before else None,
            "new_30d_low": bool(before) and price < min(before), "below_target": target is not None and price <= target,
            "target": target}


# ---------- deal searches: Bazos via its public RSS (checked by the event watcher); Vinted blocks plain
# requests, so Big G checks those with Scrapling and reports what it saw through deals_mark ----------
DEALS = "/state/deals.json"


def _deals():
    try:
        return json.load(open(DEALS))
    except (OSError, ValueError):
        return {"searches": [], "seen": []}


def _deals_save(d):
    d["seen"] = d["seen"][-3000:]
    with open(DEALS + ".tmp", "w") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(DEALS + ".tmp", DEALS)


def deal_add(site, query, max_price):
    query = " ".join(str(query).split())
    if site not in ("bazos", "vinted") or not 2 <= len(query) <= 80:
        raise ValueError("site must be bazos or vinted; query 2-80 characters")
    d = _deals()
    d["searches"] = [s for s in d["searches"] if (s["site"], s["query"]) != (site, query)]
    d["searches"].append({"site": site, "query": query, "added": str(now().date()), "primed": False,
                          "max_price": float(max_price) if max_price not in (None, "", 0, "0") else None})
    _deals_save(d)
    return {"watching": d["searches"][-1]}


def deal_remove(site, query):
    d = _deals()
    left = [s for s in d["searches"] if (s["site"], s["query"]) != (site, " ".join(str(query).split()))]
    if len(left) == len(d["searches"]):
        raise ValueError(f"no such search; searches: {d['searches']}")
    d["searches"] = left
    _deals_save(d)
    return {"removed": query}


def deals_mark(site, query, links):
    """Record listings Big G saw; returns the ones not seen before (a search's first batch is only recorded)."""
    d = _deals()
    s = next((s for s in d["searches"] if (s["site"], s["query"]) == (site, query)), None)
    if s is None:
        raise ValueError("unknown search")
    new = [l for l in dict.fromkeys(map(str, links)) if l not in d["seen"]]
    d["seen"] += new
    new, s["primed"] = (new if s["primed"] else []), True
    _deals_save(d)
    return new


def deals_check():
    """New Bazos listings (sellers only, at or under the max price) since the last check."""
    out = []
    for s in [s for s in _deals()["searches"] if s["site"] == "bazos"]:
        url = "https://www.bazos.sk/rss.php?rubriky=www&hledat=" + urllib.parse.quote_plus(s["query"])
        if s["max_price"]:
            url += f"&cenado={int(s['max_price'])}"
        items = [i for i in fetch_feed(url) if not re.match(r"(?i)\s*k[úu]pim\b", i["title"])]  # "Kúpim" = wanted ads
        if not items:  # empty or failed fetch: don't prime the search on nothing
            continue
        fresh = set(deals_mark("bazos", s["query"], [i["link"] for i in items]))
        out += [{"query": s["query"], "title": i["title"], "link": i["link"]} for i in items if i["link"] in fresh]
    return {"new": out}


def price_list():
    out = []
    for url, v in _prices().items():
        h = v["history"]
        out.append({"url": url, "name": v["name"], "target": v.get("target"),
                    "last": h[-1] if h else None, "low": min((x[1] for x in h), default=None), "points": len(h)})
    return out


# ---------- Big G's own week (for self-review) ----------
def bigg_week(days):
    import sqlite3
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    c = sqlite3.connect(f"file:{N8N_DB}?mode=ro", uri=True, timeout=10)
    runs = c.execute("select source, status, duration, promptTokens, cost, timeline, substr(coalesce(error,''),1,150) "
                     "from agent_execution where startedAt >= ?", (since,)).fetchall()
    tools, errors, by_source = {}, [], {}
    for src, status, ms, pt, cost, tl, err in runs:
        s = by_source.setdefault(src, {"runs": 0, "errors": 0, "avg_s": 0.0, "cost_usd": 0.0})
        s["runs"] += 1
        s["errors"] += status == "error"
        s["avg_s"] += (int(ms or 0) / 1000 - s["avg_s"]) / s["runs"]
        s["cost_usd"] += float(cost or 0)
        if err:
            errors.append(err)
        for e in json.loads(tl or "[]"):
            if e.get("type") == "tool-call":
                tools[e.get("name")] = tools.get(e.get("name"), 0) + 1
    asked = []
    for content, origin in c.execute("select content, origin from agents_messages where role='user' and createdAt >= ? "
                                     "order by createdAt", (since,)):
        if '"telegram"' not in (origin or ""):
            continue
        try:
            asked += [p.get("text", "")[:160] for p in json.loads(content)["content"] if p.get("type") == "text"]
        except (ValueError, KeyError, TypeError):
            pass
    for s in by_source.values():
        s["avg_s"], s["cost_usd"] = round(s["avg_s"], 1), round(s["cost_usd"], 4)
    return {"days": days, "by_source": by_source, "top_tools": sorted(tools.items(), key=lambda x: -x[1])[:15],
            "errors": errors[-10:], "lukas_asked": asked[-60:]}


# ---------- Home Assistant (tiny allowlist: Wake-on-LAN switches only) ----------
HA = "http://home-assistant.lan:8123"
HA_CONTROL = {"switch.gaming_pc": "gaming PC", "switch.second_pc": "second PC",
              "switch.ai_box": "AI box", "switch.old_server": "old server", "switch.tv": "TV"}


def ha_call(method, path, body=None):
    req = urllib.request.Request(f"{HA}{path}", method=method,
                                 headers={"Authorization": "Bearer " + homepage_var("HASS_KEY"),
                                          "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"null")


def ha_context():
    w = ha_call("GET", "/api/states/weather.forecast_home")
    try:
        fc = ha_call("POST", "/api/services/weather/get_forecasts?return_response",
                     {"entity_id": "weather.forecast_home", "type": "hourly"})
        hourly = fc["service_response"]["weather.forecast_home"]["forecast"][:12]
    except Exception:  # forecast is a nice-to-have
        hourly = []
    return {"weather": {"now": w["state"], **{k: w["attributes"].get(k) for k in ("temperature", "humidity", "wind_speed")}},
            "next_hours": [{"at": h["datetime"][11:16], "sky": h.get("condition"), "temp": h.get("temperature"),
                            "rain_mm": h.get("precipitation")} for h in hourly],
            "devices": {name: ha_call("GET", f"/api/states/{eid}")["state"] for eid, name in HA_CONTROL.items()}}


def ha_action(entity_id, action):
    if entity_id not in HA_CONTROL:
        raise ValueError(f"not allowed; only: {', '.join(f'{k} ({v})' for k, v in HA_CONTROL.items())}")
    if action not in ("turn_on", "turn_off"):
        raise ValueError("action must be turn_on or turn_off")
    ha_call("POST", f"/api/services/switch/{action}", {"entity_id": entity_id})
    return {"done": f"{action} {HA_CONTROL[entity_id]}"}


# ---------- security digest ----------
SSH_FAIL = re.compile(r"(?:Invalid user \S+ from|Connection closed by (?:invalid|authenticating) user \S+|"
                      r"Disconnected from (?:invalid|authenticating) user \S+) (\d+\.\d+\.\d+\.\d+)")
SSH_OK = re.compile(r"Accepted publickey for (\S+) from (\S+) port \d+ ssh2: \S+ (\S+)")


def security(days):
    import ssl
    from concurrent.futures import ThreadPoolExecutor
    fails, ok = {}, set()
    cutoff = now().timestamp() - days * 86400
    for name in ("auth.log.1", "auth.log"):
        path = f"/host/log/{name}"
        if not os.path.exists(path) or os.path.getmtime(path) < cutoff:
            continue
        for line in open(path, encoding="utf-8", errors="replace"):
            m = SSH_FAIL.search(line)
            if m:
                fails[m.group(1)] = fails.get(m.group(1), 0) + 1
            m = SSH_OK.search(line)
            if m:
                ok.add(f"{m.group(1)} from {m.group(2)}")
    hosts = set()
    for c in docker("GET", "/containers/json"):
        for k, v in c["Labels"].items():
            if k.startswith("traefik.http.routers.") and k.endswith(".rule"):
                hosts.update(re.findall(r"Host\(`([^`]+)`\)", v))

    def cert_days(host):  # ask Traefik directly so we see the origin cert, not Cloudflare's
        try:
            ctx = ssl.create_default_context()  # verified: an expired or wrong cert shows up as an error
            with socket.create_connection(("traefik", 443), timeout=5) as s, ctx.wrap_socket(s, server_hostname=host) as t:
                not_after = t.getpeercert()["notAfter"]
            return host, int((ssl.cert_time_to_seconds(not_after) - now().timestamp()) / 86400)
        except Exception as e:
            return host, f"error: {str(e)[:80]}"

    with ThreadPoolExecutor(8) as pool:
        certs = dict(pool.map(cert_days, sorted(hosts)))
    updates = []
    try:
        raw = demux(docker("GET", f"/containers/watchtower/logs?stdout=1&stderr=1&since={int(cutoff)}", raw=True))
        found = re.findall(r"Found new \S+ image \((\S+)\)|Creating (/\S+)", raw.decode(errors="replace"))
        updates = sorted({x for pair in found for x in pair if x})[:40]
    except ValueError:
        pass
    return {"days": days, "ssh_failed_by_ip": sorted(fails.items(), key=lambda x: -x[1])[:10],
            "ssh_failed_total": sum(fails.values()), "ssh_logins": sorted(ok),
            "certs_expiring_soon": {h: d for h, d in certs.items() if isinstance(d, str) or d < 21},
            "certs_checked": len(certs), "watchtower_updates": updates,
            "targets_down": [r["metric"].get("job") for r in prom("up == 0")]}


# ---------- watchdog (lives here, not in n8n, so it still works when n8n is down) ----------
def watchdog_findings():
    found = {}
    try:
        with urllib.request.urlopen("http://n8n:5678/healthz", timeout=10):
            pass
    except Exception:
        found["n8n"] = "n8n is down, so Big G is offline"
        return found
    import sqlite3
    c = sqlite3.connect(f"file:{N8N_DB}?mode=ro", uri=True, timeout=10)
    last = c.execute("select status, startedAt, substr(coalesce(error,''),1,120) from agent_execution "
                     "where source != 'mcp' order by startedAt desc limit 3").fetchall()
    utc = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    if len(last) == 3 and all(s == "error" for s, _, _ in last) and \
            utc - dt.datetime.fromisoformat(last[0][1][:19]) < dt.timedelta(hours=3):
        found["failing"] = f"Big G keeps failing: {last[0][2]}"
    if 11 <= now().hour < 23:
        t = c.execute("select max(startedAt) from agent_execution where source = 'task'").fetchone()[0]
        if not t or utc - dt.datetime.fromisoformat(t[:19]) > dt.timedelta(hours=4):
            found["silent"] = "Big G missed its scheduled check-ins"
    return found


def watchdog_diff(prev, found):
    """Return (new incidents, resolved incidents) between two {key: text} snapshots."""
    return ({k: v for k, v in found.items() if k not in prev}, {k: v for k, v in prev.items() if k not in found})


def watchdog_loop():
    import threading
    path = "/state/watchdog.json"

    def run():
        while True:
            try:
                prev = json.load(open(path)) if os.path.exists(path) else {}
                found = watchdog_findings()
                new, resolved = watchdog_diff(prev, found)
                for v in new.values():
                    phone_push(f"⚠️ {v}")
                if resolved:
                    phone_push("✅ Big G is back to normal")
                with open(path, "w") as f:
                    json.dump(found, f)
            except Exception as e:  # the watchdog itself must never die
                print(f"watchdog error: {e}", flush=True)
            time.sleep(600)

    threading.Thread(target=run, daemon=True).start()


USAGE = "/claude-usage"  # written by ~/.claude/usage-tap.py (Claude Code's status line)


def model_name(mid):
    parts = (mid or "").replace("claude-", "").split("-")
    return f"{parts[0].title()} {'.'.join(parts[1:])}".strip() if parts[0] else "unknown"


def plan_usage():
    """Current 5-hour and weekly Claude plan usage, from the newest status-line snapshot."""
    try:
        rec = json.load(open(f"{USAGE}/latest.json"))
    except (OSError, ValueError):
        return {"error": "no usage seen yet (it appears after a Claude session's first reply)"}
    out = {"seen": dt.datetime.fromtimestamp(rec["at"], TZ).isoformat(timespec="minutes"),
           "last_model": model_name(rec.get("model"))}
    for k in ("five_hour", "seven_day"):
        used, reset = rec["last"].get(k), (rec.get("resets") or {}).get(k)
        if used is not None:
            out[k] = {"used_pct": round(used, 1), "left_pct": round(100 - used, 1),
                      "resets": dt.datetime.fromtimestamp(reset, TZ).strftime("%a %H:%M") if reset else None}
    return out


def task_usage(task_id):
    """What one AI Inbox task's Claude session used: model and % of the 5h / weekly limits (approx.)."""
    try:
        recs = [json.load(open(f"{USAGE}/sessions/{f}")) for f in os.listdir(f"{USAGE}/sessions")]
    except OSError:
        return None
    rec = next((r for r in recs if r.get("task") == task_id), None)
    if not rec:
        return None
    now_ = plan_usage()
    out, bits = {"model": model_name(rec.get("model"))}, []
    for k, label in (("five_hour", "5h"), ("seven_day", "week")):
        a, b = rec["first"].get(k), rec["last"].get(k)
        if a is None or b is None:
            continue
        left = (now_.get(k) or {}).get("left_pct")
        out[k] = {"used_by_task_pct": round(b - a, 1), "left_now_pct": left}
        bits.append(f"{label}: ~{max(b - a, 0):.0f}% used, {left:.0f}% left"
                    + (f" (resets {now_[k]['resets']})" if k == "five_hour" and now_[k].get("resets") else ""))
    out["summary"] = " · ".join([out["model"]] + bits)
    return out


N8N_DB = "/n8n/database.sqlite"
QUOTA = re.compile(r"Quota exceeded for metric: \S*?free_tier_(\w+), limit: (\d+), model: ([\w.-]+)")
# Limits read off ai.dev/rate-limit, e.g. {"gemini-3.5-flash-lite": {"requests": 500}}; quota errors fill in the rest.
KNOWN_LIMITS = json.loads(os.environ.get("GEMINI_LIMITS", "{}"))


def model_steps(timeline):
    """Model requests in one agent turn: one per batch of (parallel) tool calls, plus the final answer."""
    starts = sorted(e.get("startTime") or 0 for e in timeline if e.get("type") == "tool-call")
    batches = sum(1 for i, s in enumerate(starts) if i == 0 or s - starts[i - 1] > 1500)
    return batches + (1 if any(e.get("type") == "text" for e in timeline) else 0)


def gemini_usage():
    """Big G's Gemini use since the daily free-tier reset (midnight Pacific), from n8n's own records."""
    import sqlite3
    start = dt.datetime.now(ZoneInfo("America/Los_Angeles")).replace(hour=0, minute=0, second=0, microsecond=0)
    since = start.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    c = sqlite3.connect(f"file:{N8N_DB}?mode=ro", uri=True, timeout=10)
    limits = {m: dict(v) for m, v in KNOWN_LIMITS.items()}
    for (err,) in c.execute("select error from agent_execution where error like '%Quota exceeded%'"):
        for kind, lim, m in QUOTA.findall(err):
            limits.setdefault(m, {}).setdefault(kind, int(lim))
    per, current = {}, None
    for m, tl, p, o, err in c.execute("select model, timeline, promptTokens, completionTokens, error "
                                      "from agent_execution where startedAt >= ? order by startedAt", (since,)):
        m = (m or "unknown").split("/")[-1]
        current = m
        s = per.setdefault(m, {"model": m, "turns": 0, "requests_est": 0, "input_tokens": 0, "output_tokens": 0,
                               "refused": 0})
        s["turns"] += 1
        if err:
            s["refused"] += 1
            continue
        s["requests_est"] += model_steps(json.loads(tl or "[]"))
        s["input_tokens"] += int(p or 0)
        s["output_tokens"] += int(o or 0)
    for s in per.values():
        lim = limits.get(s["model"], {})
        s["daily_request_limit"] = lim.get("requests")
        s["left_est"] = max(lim["requests"] - s["requests_est"], 0) if "requests" in lim else None
        if "input_token_count" in lim:
            s["input_tokens_per_minute_limit"] = lim["input_token_count"]
    return {"since": start.astimezone(TZ).strftime("%a %H:%M"),
            "resets": (start + dt.timedelta(days=1)).astimezone(TZ).strftime("%a %H:%M"),
            "current_model": current, "models": list(per.values()),
            "known_limits": limits,
            "note": "requests are estimated from Big G's turns (new-chat titles add a few); "
                    "a limit is only known once Google refused a request or it was read off ai.dev/rate-limit"}


def claude_tasks(limit):
    """Newest AI Inbox tasks with their status and result text."""
    out = []
    with open(f"{BRAIN}/AI-Inbox.md", encoding="utf-8") as f:
        lines = [l for l in f.read().splitlines() if re.match(r"\s*- ", l)]
    for line in reversed(lines):
        if len(out) >= limit:
            break
        m = AI_LINK.search(line)
        if not m:
            if line.lstrip().startswith("- [ ]"):
                out.append({"task": line.strip()[6:], "status": "queued"})
            continue
        try:
            note = open(f"{BRAIN}/AI/{m.group(1)}.md", encoding="utf-8").read()
        except OSError:
            note = ""
        head, _, body = note.partition("\n---\n")
        st = re.search(r"^status:\s*([\w-]+)", head, re.M)
        out.append({"id": m.group(1), "task": AI_LINK.sub("", line.strip()[6:]).strip(" ⏳❓✅❌"),
                    "status": st.group(1) if st else "unknown", "result": body.strip()[:2500],
                    "usage": task_usage(m.group(1))})
    return out


# ---------- read-only views into the homelab ----------
# Keys come from Homepage's environment (HOMEPAGE_VAR_*), read at call time and never returned.
# Paths are allowlisted per service and every response is scrubbed, because some *arr/Jellyfin
# endpoints (config/host, indexer, downloadclient, Auth/Keys) would hand out keys and passwords.
RO = {
    "sonarr": ("http://sonarr:8989", "SONARR_KEY", "X-Api-Key"),
    "sonarr-czsk": ("http://sonarr-czsk:8989", "@/czsk/config.xml", "X-Api-Key"),
    "radarr": ("http://radarr:7878", "RADARR_KEY", "X-Api-Key"),
    "prowlarr": ("http://prowlarr:9696", "PROWLARR_KEY", "X-Api-Key"),
    "jellyfin": ("http://jellyfin:8096", "JELLYFIN_KEY", "Authorization"),
    "homeassistant": ("http://home-assistant.lan:8123", "HASS_KEY", "Authorization"),
    "qbittorrent": ("http://gluetun:8080", None, None),
    "seerr": ("http://seerr:5055", None, "X-Api-Key"),
}
ARR_OK = ("series", "movie", "calendar", "queue", "history", "wanted/missing", "wanted/cutoff", "health",
          "diskspace", "system/status", "episode", "rootfolder", "qualityprofile", "tag", "blocklist")
RO_PATHS = {
    "sonarr": tuple(f"/api/v3/{p}" for p in ARR_OK),
    "sonarr-czsk": tuple(f"/api/v3/{p}" for p in ARR_OK),
    "radarr": tuple(f"/api/v3/{p}" for p in ARR_OK),
    "prowlarr": ("/api/v1/health", "/api/v1/indexerstats", "/api/v1/indexerstatus", "/api/v1/history",
                 "/api/v1/system/status"),
    "jellyfin": ("/Items", "/Users", "/Library/VirtualFolders", "/Sessions", "/System/Info/Public", "/Shows",
                 "/Movies", "/Genres", "/Persons", "/Studios"),
    "homeassistant": ("/api/states", "/api/history/period", "/api/logbook", "/api/calendars", "/api/config"),
    "qbittorrent": ("/api/v2/torrents/info", "/api/v2/transfer/info", "/api/v2/app/version"),
    "seerr": ("/api/v1/request", "/api/v1/media", "/api/v1/search", "/api/v1/status"),
}
SECRET_KEY = re.compile(r"(api_?key|apikey|password|passwd|token|secret|cookie|auth|private_?key|credential)", re.I)
SLIM = {"images", "alternateTitles", "remotePoster", "ImageTags", "BackdropImageTags", "ImageBlurHashes",
        "entity_picture", "MediaSources", "Chapters"}
_homepage_env = {"at": 0, "env": {}}


def homepage_var(name):
    if now().timestamp() - _homepage_env["at"] > 600:
        env = docker("GET", "/containers/homepage/json")["Config"]["Env"]
        _homepage_env.update(at=now().timestamp(), env=dict(e.split("=", 1) for e in env if "=" in e))
    return _homepage_env["env"].get(f"HOMEPAGE_VAR_{name}", "")


def scrub(v, depth=0):
    if isinstance(v, dict):
        return {k: ("[hidden]" if SECRET_KEY.search(k) and isinstance(x, (str, int)) else scrub(x, depth + 1))
                for k, x in v.items() if k not in SLIM}
    if isinstance(v, list):
        return [scrub(x, depth + 1) for x in v]
    if isinstance(v, str) and len(v) > 400:
        return v[:400] + "…"
    return v


def path_allowed(path, prefixes):
    # Upstreams decode %2e%2e and friends, so refuse encodings and dot segments outright,
    # and match whole segments: "/Users" must not admit "/UsersAdmin".
    if "%" in path or "\\" in path or any(seg in (".", "..") for seg in path.split("/")):
        return False
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def ro_get(service, path, params):
    if service not in RO:
        raise ValueError(f"unknown service; one of {', '.join(RO)}")
    if not path_allowed(path, RO_PATHS[service]):
        raise ValueError(f"path not allowed for {service}; allowed prefixes: {', '.join(RO_PATHS[service])}")
    base, key, header = RO[service]
    headers = {}
    if service == "seerr":
        headers = seerr_headers()
    elif service == "qbittorrent":
        headers = {"Cookie": qbit_login()}
    elif key and key.startswith("@"):
        xml = open(key[1:], encoding="utf-8").read()
        headers = {header: re.search(r"<ApiKey>([^<]+)</ApiKey>", xml).group(1)}
    elif key:
        prefix = {"homeassistant": "Bearer ", "jellyfin": 'MediaBrowser Token="'}.get(service, "")
        headers = {header: prefix + homepage_var(key) + ('"' if service == "jellyfin" else "")}
    q = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{base}{path}" + (f"?{q}" if q else ""), headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read()
    try:
        data = scrub(json.loads(body))
    except ValueError:
        data = body.decode(errors="replace")[:4000]
    text = json.dumps(data, ensure_ascii=False)
    if len(text) > 40000:
        return {"truncated": True, "hint": "narrow the query (filters, pageSize, Limit)", "data": text[:40000]}
    return data


def qbit_login():
    body = urllib.parse.urlencode({"username": homepage_var("QBIT_USER"), "password": homepage_var("QBIT_PASS")})
    req = urllib.request.Request("http://gluetun:8080/api/v2/auth/login", data=body.encode(),
                                 headers={"Referer": "http://gluetun:8080"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.headers.get("Set-Cookie", "").split(";")[0]


def containers():
    return [{"name": c["Names"][0].lstrip("/"), "image": c["Image"], "state": c["State"], "status": c["Status"],
             "project": c["Labels"].get("com.docker.compose.project", "")}
            for c in docker("GET", "/containers/json?all=1")]


def promql(query):
    return prom(query)[:200]


def homelab_docs():
    return open("/host/AGENTS.md", encoding="utf-8").read()


# ---------- business ----------
OF_DB = "/onlinefirma/online-firma.db"


def site_check(url):
    t = now().timestamp()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BigG-sitecheck"})
        with urllib.request.urlopen(req, timeout=15) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:  # DNS/TLS/timeout: report, don't fail the whole summary
        return {"url": url, "up": False, "error": str(e)[:120]}
    return {"url": url, "up": code < 500, "status": code, "ms": int((now().timestamp() - t) * 1000)}


def menufy(days):
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    gh = "https://api.github.com/repos/ironlukas1/menufy"
    hdr = {"Accept": "application/vnd.github+json", "User-Agent": "BigG"}
    commits = http_json(f"{gh}/commits?since={since}&per_page=50", headers=hdr)
    pulls = http_json(f"{gh}/pulls?state=open&per_page=20", headers=hdr)
    return {"days": days,
            "commits": [{"when": c["commit"]["author"]["date"][:16], "who": c["commit"]["author"]["name"],
                         "msg": c["commit"]["message"].splitlines()[0][:120]} for c in commits],
            "open_pull_requests": [{"title": p["title"][:120], "who": p["user"]["login"], "since": p["created_at"][:10]}
                                   for p in pulls],
            "site": site_check("https://menufy.misaligned.dev/")}


def online_firma(hours):
    import sqlite3
    cut = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    since, since_ms = cut.strftime("%Y-%m-%d %H:%M:%S"), int(cut.timestamp() * 1000)  # users/companies: text; jobs: epoch ms
    c = sqlite3.connect(f"file:{OF_DB}?mode=ro", uri=True, timeout=10)
    q = lambda sql, *a: c.execute(sql, a).fetchall()
    mask = lambda e: "…@" + e.split("@")[-1] if "@" in (e or "") else "?"
    when = lambda ms: dt.datetime.fromtimestamp(ms / 1000 if ms > 1e11 else ms, TZ).isoformat(timespec="minutes") if ms else None
    jobs = q("select status, count(*) from jobs where created >= ? group by status", since_ms)
    failed = q("select substr(coalesce(error,''),1,150) from jobs where created >= ? and (status != 'done' or error is not null) limit 10", since_ms)
    pohoda_err = q("select id, substr(coalesce(pohoda_note,''),1,150), pohoda_at from records where pohoda_state = 'error' and deleted is null")
    agents = [{"name": n, "last_seen": when(s)} for n, s in q("select name, last_seen from agents")]
    return {"hours": hours,
            "new_users": [{"name": n, "email": mask(e)} for n, e in q("select name, email from users where created >= ?", since)],
            "new_companies": [n for (n,) in q("select name from companies where created >= ?", since)],
            "reading_jobs": dict(jobs), "failed_jobs": [e for (e,) in failed],
            "pohoda_errors_open": [{"record": i, "note": n, "at": when(a)} for i, n, a in pohoda_err],
            "pohoda_agents": agents,
            "site": site_check("https://online-firma.sk/")}


DONE = re.compile(r"✅ (\d{4}-\d{2}-\d{2})")


def brain_week(days):
    since = (now().date() - dt.timedelta(days=days)).isoformat()
    cards_out = {}
    for card in cards():
        done, open_ = [], 0
        with open(f"{PROJECTS}/{card}.md", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                m = DONE.search(s)
                if s.startswith("- [x]") and m and m.group(1) >= since:
                    done.append(DUE.sub("", DONE.sub("", s[6:])).strip()[:140])
                elif s.startswith("- [ ]"):
                    open_ += 1
        if done or open_:
            cards_out[card] = {"done": done, "open": open_}
    sessions = []
    for month in sorted({since[:7], now().date().isoformat()[:7]}):
        d = f"{BRAIN}/Sessions/{month}"
        if os.path.isdir(d):
            sessions += sorted(f[:-3] for f in os.listdir(d) if f.endswith(".md") and f[:10] >= since)
    return {"since": since, "cards": cards_out, "claude_sessions": sessions[-40:]}


# ---------- news ----------
GN = "https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q="
FEEDS = {
    "ai": ["https://hnrss.org/frontpage?points=150",
           GN + urllib.parse.quote("new AI model launch Anthropic OR OpenAI OR Google OR Qwen OR DeepSeek OR Mistral"),
           "https://simonwillison.net/atom/everything/", "https://huggingface.co/blog/feed.xml",
           "https://ollama.com/blog/rss.xml", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
           GN + urllib.parse.quote("open weights model release OR llama.cpp OR local LLM")],
    "gaming": [GN + urllib.parse.quote('"GTA 6" OR "GTA VI"'), "https://www.pcgamer.com/rss/",
               "https://feeds.arstechnica.com/arstechnica/gaming", "https://www.gamingonlinux.com/article_rss.php"],
    "linux": ["https://www.phoronix.com/rss.php", "https://selfh.st/rss/", "https://blog.cachyos.org/rss.xml",
              "https://www.omgubuntu.co.uk/feed"],
    "hardware": ["https://www.tomshardware.com/feeds/all", "https://wccftech.com/feed/"],
}
ATOM = "{http://www.w3.org/2005/Atom}"
_news_cache = {}


def parse_feed(body, source):
    import email.utils
    import xml.etree.ElementTree as ET
    root, out = ET.fromstring(body), []
    for it in root.iter("item"):
        d = it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
        try:
            when = email.utils.parsedate_to_datetime(d) if "," in d else dt.datetime.fromisoformat(d.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        out.append({"title": (it.findtext("title") or "").strip(), "link": (it.findtext("link") or "").strip(),
                    "source": source, "when": when})
    for e in root.iter(f"{ATOM}entry"):
        d = e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated") or ""
        try:
            when = dt.datetime.fromisoformat(d.replace("Z", "+00:00"))
        except ValueError:
            continue
        link = e.find(f"{ATOM}link")
        out.append({"title": (e.findtext(f"{ATOM}title") or "").strip(),
                    "link": link.get("href", "") if link is not None else "", "source": source, "when": when})
    return out


def fetch_feed(url):
    hit = _news_cache.get(url)
    if hit and now().timestamp() - hit[0] < 1800:
        return hit[1]
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) BigG/1.0 news reader"})
    try:
        # stdlib expat (3.13) refuses external entities and caps entity expansion; the size cap covers the rest.
        with urllib.request.urlopen(req, timeout=15) as r:
            items = parse_feed(r.read(5_000_000), urllib.parse.urlsplit(url).netloc.replace("www.", ""))
    except Exception:  # one dead feed must not break the digest
        items = []
    _news_cache[url] = (now().timestamp(), items)
    return items


def news(hours, topic):
    from concurrent.futures import ThreadPoolExecutor
    topics = list(FEEDS) if topic in ("", "all") else [topic]
    if not set(topics) <= set(FEEDS):
        raise ValueError(f"topic must be all or one of {', '.join(FEEDS)}")
    jobs = [(t, u) for t in topics for u in FEEDS[t]]
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    with ThreadPoolExecutor(8) as pool:
        results = pool.map(lambda j: (j[0], fetch_feed(j[1])), jobs)
    out = []
    for t, items in results:
        fresh = sorted((i for i in items if i["when"].astimezone(dt.timezone.utc) >= since),
                       key=lambda i: i["when"], reverse=True)[:8]
        out += [{"topic": t, "source": i["source"], "title": i["title"][:200], "link": i["link"],
                 "when": i["when"].astimezone(TZ).isoformat(timespec="minutes")} for i in fresh]
    return sorted(out, key=lambda i: i["when"], reverse=True)[:120]


def seerr_headers():
    with open(SEERR_SETTINGS) as f:
        return {"X-Api-Key": json.load(f)["main"]["apiKey"]}


def media_search(q):
    res = http_json(f"{SEERR}/api/v1/search?" + urllib.parse.urlencode({"query": q, "page": 1}),
                    headers=seerr_headers())["results"]
    status = {1: "unknown", 2: "pending", 3: "processing", 4: "partially available", 5: "available"}
    return [{"mediaType": r["mediaType"], "tmdbId": r["id"],
             "title": r.get("title") or r.get("name"),
             "year": (r.get("releaseDate") or r.get("firstAirDate") or "")[:4],
             "status": status.get((r.get("mediaInfo") or {}).get("status"), "not requested")}
            for r in res if r.get("mediaType") in ("movie", "tv")][:6]


def media_request(media_type, tmdb_id):
    if media_type not in ("movie", "tv"):
        raise ValueError("mediaType must be movie or tv")
    body = {"mediaType": media_type, "mediaId": int(tmdb_id)}
    if media_type == "tv":
        body["seasons"] = "all"
    r = http_json(f"{SEERR}/api/v1/request", "POST", body, seerr_headers())
    return {"requested": media_type, "tmdbId": int(tmdb_id), "requestId": r.get("id")}


# ---------- http ----------

ROUTES = {
    ("GET", "/status"): lambda q, b: status(),
    ("GET", "/logs"): lambda q, b: logs(q["container"], min(int(q.get("lines", 60)), 300)),
    ("POST", "/restart"): lambda q, b: restart(b["container"]),
    ("POST", "/cleanup"): lambda q, b: cleanup(),
    ("POST", "/push"): lambda q, b: phone_push(b.get("text", "")),
    ("GET", "/cards"): lambda q, b: cards(),
    ("GET", "/tasks/due"): lambda q, b: due_tasks(min(int(q.get("days", 1)), 60)),
    ("POST", "/task"): lambda q, b: add_task(b.get("text", ""), b.get("due") or None, b.get("card") or "personal"),
    ("POST", "/claude"): lambda q, b: claude_queue(b.get("task", "")),
    ("GET", "/claude/tasks"): lambda q, b: claude_tasks(min(int(q.get("limit", 5)), 20)),
    ("GET", "/claude/news"): lambda q, b: claude_news(),
    ("GET", "/claude/usage"): lambda q, b: plan_usage(),
    ("GET", "/gemini/usage"): lambda q, b: gemini_usage(),
    ("GET", "/watches"): lambda q, b: watches(),
    ("POST", "/watches"): lambda q, b: add_watch(b.get("text", "")),
    ("POST", "/watches/close"): lambda q, b: close_watch(b.get("text", ""), b.get("note", "")),
    ("GET", "/ro"): lambda q, b: ro_get(q.pop("service", ""), q.pop("path", ""),
                                        dict(json.loads(q.pop("params", "") or "{}"), **q)),
    ("GET", "/containers"): lambda q, b: containers(),
    ("GET", "/promql"): lambda q, b: promql(q["query"]),
    ("GET", "/docs"): lambda q, b: homelab_docs(),
    ("GET", "/business/menufy"): lambda q, b: menufy(min(int(q.get("days", 7)), 31)),
    ("GET", "/business/onlinefirma"): lambda q, b: online_firma(min(int(q.get("hours", 24)), 24 * 14)),
    ("GET", "/brain/week"): lambda q, b: brain_week(min(int(q.get("days", 7)), 31)),
    ("POST", "/journal"): lambda q, b: journal_add(b.get("text", "")),
    ("GET", "/journal"): lambda q, b: journal_read(q.get("date", str(now().date()))),
    ("GET", "/state-note"): lambda q, b: state_get(),
    ("POST", "/state-note"): lambda q, b: state_put(b.get("text", "")),
    ("POST", "/ping"): lambda q, b: ping_request(b.get("priority", "normal"), b.get("reason", "")),
    ("GET", "/told"): lambda q, b: told_recently(),
    ("GET", "/research"): lambda q, b: list_open("research"),
    ("POST", "/research"): lambda q, b: list_add("research", b.get("topic", "")),
    ("POST", "/research/done"): lambda q, b: list_close("research", b.get("topic", ""), b.get("note", "")),
    ("GET", "/opps"): lambda q, b: list_open("opps"),
    ("POST", "/opps"): lambda q, b: list_add("opps", b.get("text", "")),
    ("POST", "/opps/done"): lambda q, b: list_close("opps", b.get("text", ""), b.get("note", "")),
    ("GET", "/deals"): lambda q, b: _deals()["searches"],
    ("POST", "/deals/add"): lambda q, b: deal_add(b.get("site", ""), b.get("query", ""), b.get("max_price")),
    ("POST", "/deals/remove"): lambda q, b: deal_remove(b.get("site", ""), b.get("query", "")),
    ("POST", "/deals/mark"): lambda q, b: {"new": deals_mark(b.get("site", ""), b.get("query", ""), b.get("links") or [])},
    ("POST", "/deals/check"): lambda q, b: deals_check(),
    ("GET", "/prices"): lambda q, b: price_list(),
    ("POST", "/prices/track"): lambda q, b: price_track(b.get("url", ""), b.get("name", ""), b.get("target")),
    ("POST", "/prices/untrack"): lambda q, b: price_untrack(b.get("url", "")),
    ("POST", "/prices/record"): lambda q, b: price_record(b.get("url", ""), b.get("price")),
    ("GET", "/bigg/week"): lambda q, b: bigg_week(min(int(q.get("days", 7)), 31)),
    ("GET", "/ha/context"): lambda q, b: ha_context(),
    ("POST", "/ha/action"): lambda q, b: ha_action(b.get("entity_id", ""), b.get("action", "")),
    ("GET", "/security"): lambda q, b: security(min(int(q.get("days", 7)), 14)),
    ("GET", "/news"): lambda q, b: news(min(int(q.get("hours", 24)), 168), q.get("topic", "all")),
    ("GET", "/media/search"): lambda q, b: media_search(q["q"]),
    ("POST", "/media/request"): lambda q, b: media_request(b.get("mediaType"), b.get("tmdbId")),
}


class Handler(BaseHTTPRequestHandler):
    def _go(self, method):
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send(401, {"error": "unauthorized"})
        url = urllib.parse.urlsplit(self.path)
        route = ROUTES.get((method, url.path))
        if not route:
            return self._send(404, {"error": f"no route {method} {url.path}"})
        q = dict(urllib.parse.parse_qsl(url.query))
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            self._send(200, route(q, body))
        except (ValueError, KeyError, OSError, urllib.error.URLError) as e:
            self._send(400, {"error": str(e)})

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")

    def _send(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    watchdog_loop()
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
