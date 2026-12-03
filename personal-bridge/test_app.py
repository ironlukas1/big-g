# Self-check (runs inside the image): docker run --rm -v $PWD:/app -w /app personal-bridge:0.1 python test_app.py
import base64
import email

import app

assert app.creds("Basic " + base64.b64encode(b"me@x.sk:p:w").decode()) == ("me@x.sk", "p:w")
for bad in (None, "Bearer x"):
    try:
        app.creds(bad)
        raise SystemExit("expected PermissionError")
    except PermissionError:
        pass

html = email.message_from_string("Content-Type: text/html\n\n<style>x{}</style><p>Hi <b>there</b></p>")
assert " ".join(app.text_of(html).split()) == "Hi there"
assert app.dec("=?utf-8?q?Dobr=C3=BD_de=C5=88?=") == "Dobrý deň"


class T:
    name = "Matematika"


assert app.name(T()) == "Matematika" and app.name([T(), None]) == ["Matematika", None]

for uids, label in (([], None), (["1"], "x; DELETE"), (["1"], "")):
    try:
        app.gmail_change("u", "p", uids, label)
        raise SystemExit(f"expected ValueError for {uids} {label!r}")
    except ValueError:
        pass
try:
    app.gmail_change("u", "p", ["1 OR 2"])
    raise SystemExit("expected ValueError for non-digit uid")
except ValueError:
    pass
assert app.mutf7("Sorted/Codes & Security") == "Sorted/Codes &- Security"
assert app.mutf7("Škola") == "&AWA-kola" and app.mutf7("Sorted/Jobs") == "Sorted/Jobs"
assert app.all_mail_name([b'(\\HasNoChildren) "/" "INBOX"',
                          b'(\\All \\HasNoChildren) "/" "[Gmail]/V&AWE-etky spr&AOE-vy"']) == '"[Gmail]/V&AWE-etky spr&AOE-vy"'
try:
    app.gmail_search("u", "p", "   ", 5)
    raise SystemExit("expected ValueError for empty query")
except ValueError:
    pass
for bad in ("", "../x", "a b", "short"):
    try:
        app.drive_read("tok", bad)
        raise SystemExit(f"expected ValueError for {bad!r}")
    except ValueError:
        pass
print("ok")
