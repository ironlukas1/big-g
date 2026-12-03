"""personal-bridge: Big G's read access to EduPage and Gmail.

Credentials never live here: n8n sends them per request as HTTP Basic auth (EduPage
username/password, or Gmail address + app password). Gmail can only be read, labelled
and archived; nothing is ever deleted or sent. Grades are left out on purpose (the user
did not want them tracked).
"""
import base64
import datetime as dt
import email
import email.header
import hashlib
import imaplib
import json
import os
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

from edupage_api import Edupage

TZ = ZoneInfo("Europe/Bratislava")
SUBDOMAIN = os.environ["EDUPAGE_SUBDOMAIN"]
SKIP_EVENTS = {"GRADE", "TEST_RESULT", "GRADES_DOC", "EXAM_EVALUATION"}
_sessions, _lock = {}, threading.Lock()


# ---------- EduPage ----------

def edupage(user, pw):
    key = hashlib.sha256(f"{user}\0{pw}".encode()).hexdigest()
    with _lock:
        hit = _sessions.get(key)
        if hit and time.time() - hit[1] < 1800:
            return hit[0]
        e = Edupage()
        if e.login(user, pw, SUBDOMAIN) is not None:
            raise PermissionError("EduPage asks for two-factor confirmation; not supported yet")
        _sessions[key] = (e, time.time())
        return e


def name(x):
    if x is None:
        return None
    if isinstance(x, list):
        return [name(i) for i in x]
    for attr in ("name", "short", "firstname"):
        v = getattr(x, attr, None)
        if v:
            return v if attr != "firstname" else f"{v} {getattr(x, 'lastname', '')}".strip()
    return str(x)


def school_day(e, day):
    tt = e.get_my_timetable(day)
    lessons = [{"period": l.period, "start": str(l.start_time)[:5], "end": str(l.end_time)[:5],
                "subject": name(l.subject), "teachers": name(l.teachers), "rooms": name(l.classrooms),
                "cancelled": l.is_cancelled, "event": l.is_event, "topic": l.curriculum}
               for l in (tt.lessons if tt else [])]
    changes = [{"class": name(c.change_class), "lesson": c.lesson_n, "title": c.title, "action": str(c.action)}
               for c in (e.get_timetable_changes(day) or [])]
    return {"date": day.isoformat(), "weekday": day.strftime("%A"), "lessons": lessons, "changes": changes}


def school_updates(e, days):
    since = dt.date.today() - dt.timedelta(days=days)
    out = []
    for ev in e.get_notification_history(since):
        kind = getattr(ev.event_type, "name", str(ev.event_type))
        if kind in SKIP_EVENTS or ev.is_removed:
            continue
        out.append({"type": kind, "text": (ev.text or "")[:600], "from": name(ev.author),
                    "posted": str(ev.timestamp)[:16], "due": str(ev.event_time)[:16] if ev.event_time else None,
                    "done": ev.is_done})
    return sorted(out, key=lambda x: x["posted"], reverse=True)[:80]


# ---------- Gmail (IMAP) ----------

def imap(user, pw):
    m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
    m.login(user, pw)
    return m


def dec(s):
    return str(email.header.make_header(email.header.decode_header(s or "")))


def text_of(msg):
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_type() == "text/plain" and not part.get_filename():
            raw = part.get_payload(decode=True) or b""
            return raw.decode(part.get_content_charset() or "utf-8", errors="replace")
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_type() == "text/html":
            raw = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", errors="replace")
            return re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", raw))
    return ""


def summaries(m, uids):
    out = []
    for uid in reversed(uids):
        typ, data = m.uid("fetch", uid, "(FLAGS X-GM-LABELS BODY.PEEK[]<0.60000>)")
        meta = data[0][0].decode(errors="replace")
        msg = email.message_from_bytes(data[0][1])
        out.append({"uid": uid.decode(), "from": dec(msg["From"]), "subject": dec(msg["Subject"]),
                    "date": msg["Date"], "unread": "\\Seen" not in meta,
                    "labels": re.findall(r'X-GM-LABELS \((.*?)\)', meta)[0] if "X-GM-LABELS" in meta else "",
                    "snippet": " ".join(text_of(msg).split())[:400]})
    return out


def gmail_inbox(user, pw, days, limit):
    m = imap(user, pw)
    try:
        m.select("INBOX", readonly=True)
        since = (dt.date.today() - dt.timedelta(days=days)).strftime("%d-%b-%Y")
        return summaries(m, m.uid("search", None, f"SINCE {since}")[1][0].split()[-limit:])
    finally:
        m.logout()


def all_mail_name(list_lines):
    """The (possibly localized) name of Gmail's All Mail folder, from an IMAP LIST reply."""
    for line in list_lines:
        flags, _, name = line.decode().partition(') "/" ')
        if "\\All" in flags:
            return name
    raise ValueError("no All Mail folder")


def gmail_search(user, pw, query, limit):
    """Gmail search syntax (label:, from:, newer_than: ...) over all mail, read-only. No uids are returned:
    they belong to All Mail, while archive/label work on Inbox uids."""
    query = " ".join(str(query).split())[:200]
    if not query:
        raise ValueError("empty query")
    m = imap(user, pw)
    try:
        m.select(all_mail_name(m.list()[1]), readonly=True)
        m.literal = query.encode()  # sent as an IMAP literal, so quotes and diacritics need no escaping
        found = summaries(m, m.uid("search", "CHARSET", "UTF-8", "X-GM-RAW")[1][0].split()[-limit:])
        return [{k: v for k, v in f.items() if k != "uid"} for f in found]
    finally:
        m.logout()


def mutf7(s):
    """IMAP modified UTF-7 (RFC 3501 5.1.3) for label names: '&' and non-ASCII must be encoded."""
    out, run = [], ""
    for ch in s + "\0":
        if ch != "\0" and not 0x20 <= ord(ch) <= 0x7e:
            run += ch
            continue
        if run:
            out.append("&" + base64.b64encode(run.encode("utf-16-be")).decode().rstrip("=").replace("/", ",") + "-")
            run = ""
        if ch != "\0":
            out.append("&-" if ch == "&" else ch)
    return "".join(out)


def gmail_change(user, pw, uids, label=None):
    uids = [str(int(u)) for u in uids][:100]  # digits only: nothing else reaches the IMAP command
    if not uids:
        raise ValueError("no uids")
    if label is not None and not re.fullmatch(r"[\w .&/-]{1,60}", label):
        raise ValueError("label may only use letters, digits, space and . & / - _")
    m = imap(user, pw)
    try:
        m.select("INBOX")
        if label is None:  # archive = drop the Inbox label; the mail stays in All Mail
            typ, _ = m.uid("store", ",".join(uids), "-X-GM-LABELS", "(\\Inbox)")
        else:
            m.create(f'"{mutf7(label)}"')  # harmless if it already exists
            typ, _ = m.uid("store", ",".join(uids), "+X-GM-LABELS", f'("{mutf7(label)}")')
        return {"ok": typ == "OK", "uids": uids, "label": label, "archived": label is None}
    finally:
        m.logout()


# ---------- Google Drive (read) ----------
# n8n attaches the user's short-lived Google access token (its "Google Drive account" credential);
# it is only ever sent to Google's Drive API below, never stored.
DRIVE = "https://www.googleapis.com/drive/v3/files"
EXPORT = {"application/vnd.google-apps.document": "text/plain",
          "application/vnd.google-apps.spreadsheet": "text/csv",
          "application/vnd.google-apps.presentation": "text/plain"}


def drive_get(url, token, limit=None):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(limit) if limit else r.read()


def drive_read(token, fid):
    if not re.fullmatch(r"[\w-]{10,200}", fid or ""):
        raise ValueError("bad file id")
    meta = json.loads(drive_get(f"{DRIVE}/{fid}?fields=id,name,mimeType,size,modifiedTime,webViewLink"
                                "&supportsAllDrives=true", token))
    mt = meta.get("mimeType", "")
    if mt in EXPORT:
        url = f"{DRIVE}/{fid}/export?mimeType={urllib.parse.quote(EXPORT[mt])}"
    elif mt.startswith("text/") or mt in ("application/json", "application/xml"):
        url = f"{DRIVE}/{fid}?alt=media&supportsAllDrives=true"
    else:
        return {"file": meta, "content": None, "note": "not a text document (e.g. PDF, image); only its details are available"}
    text = drive_get(url, token, 3_000_000).decode("utf-8", errors="replace")
    return {"file": meta, "content": text[:40000], "truncated": len(text) > 40000}


# ---------- HTTP ----------

def creds(header):
    if not header or not header.startswith("Basic "):
        raise PermissionError("missing credentials")
    user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
    return user, pw


class Handler(BaseHTTPRequestHandler):
    def _go(self, method):
        url = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            route = (method, url.path)
            if route == ("GET", "/drive/read"):
                auth = self.headers.get("Authorization") or ""
                if not auth.startswith("Bearer "):
                    raise PermissionError("missing Google token")
                return self._send(200, drive_read(auth[7:], q.get("id", "")))
            user, pw = creds(self.headers.get("Authorization"))
            if route == ("GET", "/edupage/day"):
                day = dt.date.fromisoformat(q.get("date") or dt.datetime.now(TZ).date().isoformat())
                res = school_day(edupage(user, pw), day)
            elif route == ("GET", "/edupage/updates"):
                res = school_updates(edupage(user, pw), min(int(q.get("days", 7)), 60))
            elif route == ("GET", "/gmail/inbox"):
                res = gmail_inbox(user, pw, min(int(q.get("days", 2)), 30), min(int(q.get("limit", 30)), 100))
            elif route == ("GET", "/gmail/search"):
                res = gmail_search(user, pw, q.get("q", ""), min(int(q.get("limit", 20)), 50))
            elif route == ("POST", "/gmail/archive"):
                res = gmail_change(user, pw, body.get("uids") or [])
            elif route == ("POST", "/gmail/label"):
                res = gmail_change(user, pw, body.get("uids") or [], str(body.get("label", "")))
            else:
                return self._send(404, {"error": "unknown route"})
            self._send(200, res)
        except PermissionError as e:
            self._send(401, {"error": str(e)})
        except imaplib.IMAP4.error as e:
            self._send(401 if "AUTH" in str(e).upper() else 400, {"error": f"gmail: {e}"})
        except Exception as e:  # report, don't crash; never echo credentials
            self._send(400, {"error": f"{type(e).__name__}: {e}"[:300]})

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")

    def _send(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # path + status only, never headers
        print(f"{self.command} {urllib.parse.urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
