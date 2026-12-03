# Self-check for the parts that write files: python3 test_app.py
import os
import tempfile

os.environ.setdefault("OPS_TOKEN", "test")
import app

b = tempfile.mkdtemp()
app.BRAIN = b
os.makedirs(f"{b}/AI")
with open(f"{b}/AI-Inbox.md", "w") as f:
    f.write("# AI Inbox\n> - [ ] instructions\n- [x] old ✅ 2026-10-21 [[Brain/AI/A-261021-4cfc]]")
with open(f"{b}/AI/A-261021-4cfc.md", "w") as f:
    f.write("---\ntask: \"old\"\nstatus: done\n---\n\nDone. The answer.\n")
app.claude_queue("  check\nthe  logs ")
assert open(f"{b}/AI-Inbox.md").read().endswith("A-261021-4cfc]]\n- [ ] check the logs\n")
t = app.claude_tasks(5)
assert t[0] == {"task": "check the logs", "status": "queued"}, t
assert t[1]["id"] == "A-261021-4cfc" and t[1]["status"] == "done" and t[1]["result"] == "Done. The answer.", t
assert t[1]["task"].startswith("old"), t

app.STATE = f"{b}/reported.json"
assert app.claude_news() == []  # first run only records what exists
with open(f"{b}/AI/A-261021-4cfc.md", "w") as f:
    f.write("---\ntask: \"old\"\nstatus: needs-you\n---\n\nWhich one?\n")
assert [t["status"] for t in app.claude_news()] == ["needs-you"]
assert app.claude_news() == []  # reported once

assert app.watches() == []
app.add_watch("RTX 5090 under 1800 EUR")
w = app.watches()
assert len(w) == 1 and w[0].startswith("RTX 5090 under 1800 EUR (added "), w
app.close_watch(w[0], "seen at 1749 EUR")
assert app.watches() == [] and "seen at 1749 EUR" in open(f"{b}/{app.LISTS['watch'][0]}").read()

s = app.scrub({"apiKey": "x", "password": 1, "title": "Dune", "images": [1], "nested": [{"token": "y", "ok": True}]})
assert s == {"apiKey": "[hidden]", "password": "[hidden]", "title": "Dune", "nested": [{"token": "[hidden]", "ok": True}]}, s
for svc, path in [("sonarr", "/api/v3/config/host"), ("jellyfin", "/Auth/Keys"), ("radarr", "/api/v3/../config"),
                  ("nope", "/")]:
    try:
        app.ro_get(svc, path, {})
        raise SystemExit(f"expected refusal for {svc} {path}")
    except ValueError:
        pass

rss = b"""<rss><channel><item><title>GTA VI PC date</title><link>https://x/1</link>
<pubDate>Fri, 27 Nov 2026 10:00:00 +0000</pubDate></item><item><title>no date</title></item></channel></rss>"""
atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>llama.cpp b9000</title>
<link href="https://y/2"/><updated>2026-11-27T11:00:00Z</updated></entry></feed>"""
r, a = app.parse_feed(rss, "x"), app.parse_feed(atom, "y")
assert [i["title"] for i in r] == ["GTA VI PC date"] and r[0]["link"] == "https://x/1", r
assert a[0]["title"] == "llama.cpp b9000" and a[0]["link"] == "https://y/2" and a[0]["when"].hour == 11, a

u = tempfile.mkdtemp()
app.USAGE = u
assert "error" in app.plan_usage() and app.task_usage("A-261128-abcd") is None
os.makedirs(f"{u}/sessions")
rec = {"task": "A-261128-abcd", "model": "claude-opus-5-5", "first": {"five_hour": 20.0, "seven_day": 40.0},
       "last": {"five_hour": 26.4, "seven_day": 41.1}, "at": 1795909228,
       "resets": {"five_hour": 1795920000, "seven_day": 1796300000}}
for p in (f"{u}/sessions/s.json", f"{u}/latest.json"):
    with open(p, "w") as f:
        f.write(__import__("json").dumps(rec))
assert app.model_name("claude-opus-5-5") == "Opus 5.5" and app.model_name("claude-haiku-5-5") == "Haiku 5.5"
pu = app.plan_usage()
assert pu["five_hour"]["left_pct"] == 73.6 and pu["seven_day"]["used_pct"] == 41.1, pu
tu = app.task_usage("A-261128-abcd")
assert tu["five_hour"]["used_by_task_pct"] == 6.4 and tu["summary"].startswith("Opus 5.5 · 5h: ~6% used, 74% left"), tu

tc = lambda t: {"type": "tool-call", "startTime": t}
assert app.model_steps([tc(1000), tc(1200), tc(9000), {"type": "text"}]) == 3  # 2 batches + answer
assert app.model_steps([{"type": "text"}]) == 1 and app.model_steps([tc(5), {"type": "suspension"}]) == 1
err = ("Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, "
       "limit: 20, model: gemini-3.6-flash, description: ...")
assert app.QUOTA.findall(err) == [("requests", "20", "gemini-3.6-flash")]

# journal / state note / research queue (generic checklist) / ping budget / prices / watchdog / ssh parsing
app.journal_add("good day, finished the app plan")
assert "finished the app plan" in app.journal_read(str(app.now().date()))["text"]
assert app.journal_read("2001-01-01")["text"] is None
app.state_put("# State\n- test")
assert app.state_get()["text"].startswith("# State")
app.list_add("research", "best GPU under 600 EUR")
r = app.list_open("research")
assert len(r) == 1 and r[0].startswith("best GPU"), r
app.list_close("research", r[0], "saved: Research - GPU.txt")
assert app.list_open("research") == []
app.PINGS = f"{b}/pings.json"
got = [app.ping_request("normal", f"n{i}")["allowed"] for i in range(app.PING_MAX + 1)]
assert got == [True] * app.PING_MAX + [False], got
assert app.ping_request("high", "server down")["allowed"]
r = app.ping_request("log", "morning briefing: Spanish olympiad 9:40 IKT7")
assert r["allowed"] and r["normal_used"] == app.PING_MAX and r["told_recently"][-1].endswith("Spanish olympiad 9:40 IKT7"), r
assert app.told_recently()[0].startswith(str(app.now().date())) and len(app.told_recently()) == app.PING_MAX + 2
app.PRICES = f"{b}/prices.json"
url = "https://www.alza.sk/rtx-5090"
app.price_track(url, "RTX 5090", "1800")
assert app.price_record(url, 1999)["new_30d_low"] is False  # first point: nothing to compare with
p = app._prices(); p[url]["history"].insert(0, [str(app.now().date() - app.dt.timedelta(days=3)), 2100.0]); app._prices_save(p)
rec = app.price_record(url, 1790)
assert rec["new_30d_low"] and rec["below_target"] and rec["low_30d_before"] == 2100.0, rec
for bad in ("http://x.sk/a", "javascript:alert(1)", ""):
    try:
        app.price_track(bad, "x", None)
        raise SystemExit(f"expected ValueError for {bad!r}")
    except ValueError:
        pass
assert app.watchdog_diff({"n8n": "down"}, {"silent": "quiet"}) == ({"silent": "quiet"}, {"n8n": "down"})
assert app.watchdog_diff({"a": "x"}, {"a": "x"}) == ({}, {})
assert app.SSH_FAIL.search("sshd[1]: Connection closed by invalid user admin 1.2.3.4 port 5 [preauth]").group(1) == "1.2.3.4"
assert app.SSH_OK.search("Accepted publickey for ocino from 9.9.9.9 port 5 ssh2: ED25519 SHA256:abc").groups() == \
    ("ocino", "9.9.9.9", "SHA256:abc")
app.list_add("opps", "[hackathon] Junction 2027, deadline 2027-01-10 https://x")
assert app.list_open("opps")[0].startswith("[hackathon] Junction 2027")
app.DEALS = f"{b}/deals.json"
for bad in (("ebay", "rtx"), ("bazos", "x")):
    try:
        app.deal_add(*bad, None)
        raise SystemExit(f"expected ValueError for {bad}")
    except ValueError:
        pass
app.deal_add("bazos", " rtx  3090 ", "600")
feed = [{"title": "RTX 3090 Founders: 550", "link": "https://pc.bazos.sk/inzerat/1/a.php"},
        {"title": "Kúpim RTX 3090: 500", "link": "https://pc.bazos.sk/inzerat/2/b.php"}]
app.fetch_feed = lambda url: feed if "cenado=600" in url and "rtx+3090" in url else []
assert app.deals_check() == {"new": []}  # first batch only primes the search
feed.append({"title": "RTX 3090 Gaming OC: 520", "link": "https://pc.bazos.sk/inzerat/3/c.php"})
assert app.deals_check() == {"new": [{"query": "rtx 3090", "title": "RTX 3090 Gaming OC: 520",
                                      "link": "https://pc.bazos.sk/inzerat/3/c.php"}]}
assert app.deals_check() == {"new": []}  # reported once; the wanted ad never
app.deal_add("vinted", "steam deck", 300)
assert app.deals_mark("vinted", "steam deck", ["v/1"]) == [] and app.deals_mark("vinted", "steam deck", ["v/1", "v/2"]) == ["v/2"]
app.deal_remove("vinted", "steam deck")
assert [s["query"] for s in app._deals()["searches"]] == ["rtx 3090"]
try:
    app.ha_action("switch.chladnicka", "turn_off")  # the fridge must never be switchable
    raise SystemExit("fridge was allowed")
except ValueError:
    pass

d = tempfile.mkdtemp()
app.PROJECTS = d
with open(f"{d}/personal.md", "w") as f:
    f.write("---\ntype: project\n---\n\n# Personal\n\n## Tasks\n- [x] old\n\n## Notes\nkeep\n")
with open(f"{d}/bare.md", "w") as f:
    f.write("# Bare\n")

app.add_task("  buy   milk ", "2026-12-01")
app.add_task("call Jakub", card="bare")
assert open(f"{d}/personal.md").read() == (
    "---\ntype: project\n---\n\n# Personal\n\n## Tasks\n- [x] old\n- [ ] buy milk 📅 2026-12-01\n\n## Notes\nkeep\n")
assert open(f"{d}/bare.md").read().endswith("## Tasks\n- [ ] call Jakub")
due = app.due_tasks(3650)
assert [t["task"] for t in due] == ["buy milk"] and due[0]["due"] == "2026-12-01", due
assert app.due_tasks(-36500) == []
with open(f"{d}/personal.md", "a") as f:
    f.write(f"- [x] shipped it ✅ {app.now().date()}\n- [x] ancient ✅ 2001-01-01\n")
w = app.brain_week(7)
assert w["cards"]["personal"]["done"] == ["shipped it"] and w["cards"]["personal"]["open"] == 1, w
for bad in [lambda: app.add_task("x", card="../etc"), lambda: app.add_task("x", "tomorrow"), lambda: app.add_task(" ")]:
    try:
        bad()
        raise SystemExit("expected ValueError")
    except ValueError:
        pass
jf = app.RO_PATHS["jellyfin"]
assert app.path_allowed("/Items", jf) and app.path_allowed("/Users/abc/Items", jf)
for sneaky in ["/Items/../System/Configuration", "/Items/%2e%2e/System", "/UsersAdmin", "/Items/./x", "/Items\\..\\x"]:
    assert not app.path_allowed(sneaky, jf), sneaky
print("ok")
