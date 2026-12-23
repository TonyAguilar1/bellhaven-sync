"""Local review app: http://localhost:8000"""
import html
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, quote, urlparse

import config
import store
import writeback
from crm import CRM

e = lambda v: html.escape(str(v), quote=True)
FORM_KEY = secrets.token_urlsafe(16)  # stops other web pages from posting approvals
KINDS = {"create": "New account", "chow": "Change of ownership", "reparent": "Wrong parent", "fix": "Outdated details",
         "duplicate": "Duplicate", "missing": "Not on website", "cosmetic": "Name wording"}
LABELS = {"parent_id": "Parent", "name": "Name", "billing_street": "Street", "billing_city": "City",
          "billing_state": "State", "billing_zip": "Zip", "care_type": "Care type", "status": "Status",
          "phone": "Phone", "note": "Note", "chow_current_account": "CHOW current account",
          "duplicate_of_account": "Duplicate of"}
CSS = """
body{margin:0;font:15px/1.5 system-ui,sans-serif;color:#1d2733;background:#f4f6f8}
header{background:#17324d;color:#fff;padding:14px 24px}header b{font-size:18px;margin-right:24px}
header a{color:#cfe0ee;margin-right:18px;text-decoration:none}header a.on{color:#fff;border-bottom:2px solid #fff}
main{max-width:900px;margin:0 auto;padding:20px}
.card{background:#fff;border:1px solid #dbe1e7;border-radius:8px;padding:18px 20px;margin:0 0 16px}
h2{font-size:17px;margin:6px 0}.tag{font-size:12px;border-radius:4px;padding:2px 8px;background:#e5edf5;margin-right:6px}
.low{background:#eee}.medium{background:#fdf0cf}.high{background:#dcf1e2}
table{border-collapse:collapse;width:100%;margin:10px 0}td,th{text-align:left;padding:5px 10px;border-bottom:1px solid #edf0f3;vertical-align:top}td:last-child{overflow-wrap:anywhere}
th{font-size:12px;color:#5c6b79}.old{color:#93372f}.new{color:#1d6b3a;font-weight:600}
ul{padding-left:18px;margin:8px 0;color:#3c4a57}li{overflow-wrap:anywhere}
button{font:inherit;padding:7px 18px;border-radius:6px;border:1px solid #b9c3cc;background:#fff;cursor:pointer}
button.ok{background:#1d6b3a;border-color:#1d6b3a;color:#fff}input[type=text]{font:inherit;padding:6px 10px;border:1px solid #b9c3cc;border-radius:6px;width:260px}
.msg{padding:10px 14px;border-radius:6px;background:#fbe4e1;margin-bottom:16px}.msg.good{background:#dcf1e2}.muted{color:#5c6b79}
"""


def account_link(account_id):
    url = f"{config.SITE_BASE}/crm/{config.CRM_TOKEN}/accounts/{account_id}"
    return f'<a href="{e(url)}" target="_blank" rel="noreferrer">{e(account_id)}</a>'


def show_value(field, value, parents):
    if value == "$new":
        return "the new account"
    if field == "parent_id":
        return e(parents.get(value, value) or "none")
    return e(value) if value != "" else '<span class="muted">empty</span>'


def card(p, parents):
    out = [f'<div class="card" id="p{p["id"]}"><span class="tag">{e(KINDS[p["kind"]])}</span>'
           f'<span class="tag {e(p["confidence"])}">{e(p["confidence"])} confidence</span><h2>{e(p["title"])}</h2>']
    for s in p["steps"]:
        if s["op"] == "create":
            made = f' · created as {account_link(p["created_id"])}' if p["created_id"] else ""
            out.append(f"<b>Create a new account</b>{made}<table><tr><th>Field</th><th>Value</th></tr>")
            out += [f'<tr><td>{e(LABELS.get(k, k))}</td><td class="new">{show_value(k, v, parents)}</td></tr>'
                    for k, v in s["changes"].items()]
        else:
            before = p["snapshot"][s["id"]]
            out.append(f'<b>Update {e(before["name"])}</b> · {account_link(s["id"])}'
                       "<table><tr><th>Field</th><th>Now</th><th>After</th></tr>")
            out += [f'<tr><td>{e(LABELS.get(k, k))}</td><td class="old">'
                    f'{show_value(k, before[k], parents) if k in before else ""}</td>'
                    f'<td class="new">{show_value(k, v, parents)}</td></tr>' for k, v in s["changes"].items()]
        out.append("</table>")
    out.append("<b>Evidence</b><ul>" + "".join(f"<li>{e(x)}</li>" for x in p["evidence"]) + "</ul>")
    if p["error"]:
        out.append(f'<div class="msg">Last attempt failed: {e(p["error"])}</div>')
    if p["status"] in ("pending", "failed"):
        out.append(f'<form method="post" action="/decide"><input type="hidden" name="key" value="{FORM_KEY}">'
                   f'<input type="hidden" name="id" value="{p["id"]}">'
                   '<button class="ok" name="do" value="approve">Approve and write to CRM</button> '
                   '<button name="do" value="reject">Reject</button> '
                   '<input type="text" name="reason" placeholder="Reason for rejecting (optional)"></form>')
    else:
        reason = f' · {e(p["reason"])}' if p["reason"] else ""
        out.append(f'<span class="muted">{e(p["status"].capitalize())} {e(p["decided_at"])}{reason}</span>')
    return "".join(out) + "</div>"


def page(path, body, db):
    n = len(store.listing(db, "pending", "failed"))
    tabs = [("/", f"To review ({n})"), ("/decided", "Decided"), ("/matches", "All matches")]
    nav = "".join(f'<a href="{u}" class="{"on" if u == path else ""}">{t}</a>' for u, t in tabs)
    return (f"<!doctype html><html lang=en><meta charset=utf-8><title>Bellhaven review</title><style>{CSS}</style>"
            f"<header><b>Bellhaven review</b>{nav}</header><main>{body}</main></html>")


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, code=200, location=None):
        self.send_response(code)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        url = urlparse(self.path)
        db = store.connect()
        try:
            run = store.last_run(db)
            if url.path == "/":
                items = store.listing(db, "pending", "failed")
                body = "".join(card(p, self.server.parent_names) for p in items) or '<div class="card">Nothing to review.</div>'
                if run:
                    body = f'<p class="muted">Last run {e(run["at"])} · {run["locations"]} website locations</p>' + body
                q = parse_qs(url.query)
                if "error" in q:
                    body = f'<div class="msg">{e(q["error"][0])}</div>' + body
                if "done" in q and (p := store.get(db, int(q["done"][0]))):
                    ids = [p["created_id"]] * bool(p["created_id"]) + [s["id"] for s in p["steps"] if s["op"] == "patch"]
                    links = " · ".join(account_link(i) for i in ids) if p["status"] == "approved" else ""
                    body = f'<div class="msg good">{e(p["status"].capitalize())}: {e(p["title"])} {links}</div>' + body
            elif url.path == "/decided":
                items = store.listing(db, "approved", "rejected")
                body = "".join(card(p, self.server.parent_names) for p in items) or '<div class="card">No decisions yet.</div>'
            elif url.path == "/matches":
                rows = json.loads(run["matches"]) if run else []
                body = ('<div class="card"><table><tr><th>Website location</th><th>CRM account</th><th>Result</th></tr>'
                        + "".join(f'<tr><td>{e(m["location"])}</td><td>{account_link(m["account"]) if m["account"] else ""}'
                                  f'</td><td>{e(m["result"])}</td></tr>' for m in rows) + "</table></div>")
            else:
                return self._send("Not found", 404)
            self._send(page(url.path, body, db))
        finally:
            db.close()

    def do_POST(self):
        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
        field = lambda k: form.get(k, [""])[0]
        if self.path != "/decide" or not secrets.compare_digest(field("key"), FORM_KEY):
            return self._send("Refused. Reload the review page and try again.", 403)
        db = store.connect()
        try:
            pid = int(field("id"))
            if field("do") == "approve":
                writeback.approve(db, self.server.crm, pid)
            elif field("do") == "reject":
                writeback.reject(db, pid, field("reason"))
            self._send("", 303, f"/?done={pid}")
        except Exception as err:
            self._send("", 303, f"/?error={quote(str(err))}")
        finally:
            db.close()

    def log_message(self, *args):
        pass


def make_server(crm, port):
    server = HTTPServer(("127.0.0.1", port), Handler)  # this computer only
    server.crm = crm
    server.parent_names = {a["account_id"]: a["name"] for a in crm.accounts() if a["name"].endswith("(Parent Account)")}
    return server


if __name__ == "__main__":
    print(f"Review app: http://localhost:{config.PORT}  (Ctrl+C to stop)")
    make_server(CRM(), config.PORT).serve_forever()
