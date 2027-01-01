#!/usr/bin/env python3
"""Bill checker app: a small page served only to this Mac.

Double-click "Bills.command" to open it. It closes itself a few minutes after
the page is closed.
"""
import base64
import json
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import bills
import lesco_page

PORT = 8765
URL = f"http://localhost:{PORT}"
IDLE_SECONDS = 300
SAVED = bills.HERE / "saved"
STATE = SAVED / "state.json"
START = {"lesco": bills.lesco_start, "sngpl": bills.sngpl_start}

pending = {}  # captcha id -> (meter, submit function, time)
lock = threading.Lock()
asking = threading.Lock()
last_seen = time.monotonic()


def key_of(meter):
    number = re.sub(r"[^0-9A-Z]", "", meter["reference"].upper())
    if meter["provider"] == "lesco" and number.isdigit():
        number += "U"  # the letter is U unless the bill says R
    return f"{meter['provider']}-{number}"


def read_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def remember(meter, **changes):
    """Save what we know about a bill, so it shows at once next time."""
    with lock:
        state = read_state()
        entry = state.setdefault(key_of(meter), {})
        if changes.get("month") and changes["month"] != entry.get("month"):
            kept = {k: entry[k] for k in ("person",) if k in entry}
            entry.clear()  # a new bill: the old due date and paid mark don't apply
            entry.update(kept)
        entry.update(changes)
        SAVED.mkdir(exist_ok=True)
        draft = STATE.with_suffix(".tmp")
        draft.write_text(json.dumps(state, indent=2))
        draft.replace(STATE)


def known_bill(meter):
    """The last bill we know of, without asking any website."""
    bill = read_state().get(key_of(meter), {})
    if meter["provider"] == "sngpl":
        bill = {"paidMonth": bill.get("paidMonth"), **bills.sngpl_last(meter)}
        if "file" in bill:
            bill["file"] = f"/saved/{bill['file'].name}"
    elif "file" in bill:
        bill["file"] = f"/bill-details?{urllib.parse.urlencode({'bill': bill['file']})}"
    bill["paid"] = bool(bill.get("month")) and bill.pop("paidMonth", None) == bill["month"]
    return bill


def worth_asking(entry, today):
    """A bill stays the same all month, so leave LESCO alone until a new one could be out."""
    if entry.get("tried") == str(today):
        return False  # once a day at most, even when LESCO didn't answer
    if not entry.get("month"):
        return True  # no bill saved yet
    try:
        if entry.get("due"):  # the next bill comes about 15 days after this one is due
            return today >= datetime.strptime(entry["due"].title(), "%d %b %y").date() + timedelta(days=14)
        month = datetime.strptime(entry["month"].title(), "%b %y").date()
        return today >= (month + timedelta(days=32)).replace(day=20)
    except ValueError:
        return True


def refresh_bill(meter, asked=False):
    """asked: someone pressed Refresh, so check whatever the date."""
    if meter["provider"] == "lesco":
        today = date.today()
        with asking:  # two open pages must not both ask
            if asked or worth_asking(read_state().get(key_of(meter), {}), today):
                remember(meter, tried=str(today))
                remember(meter, **bills.lesco_latest(meter), checked=str(today), tried=str(today))
    elif meter["provider"] != "sngpl":  # SNGPL can't refresh without a captcha
        raise bills.BillError(f"provider '{meter['provider']}' is not supported yet")
    return known_bill(meter)


def website(meter):
    """The company's own bill page, with the number already filled in."""
    if meter["provider"] == "lesco":
        batch, sub, ref, ru = bills.lesco_parts(meter)
        return f"https://ebill.lesco.gov.pk/checkbill?ref={batch}{sub}{ref}&ru={ru}"
    return f"{bills.SNGPL}/login.jsp?mdids=85&consumer={bills.gas_number(meter)}"


def describe(meter):
    if meter["provider"] == "line":
        return {**meter, "id": key_of(meter), "line": True, "bill": {}}
    return {**meter, "id": key_of(meter), "site": website(meter), "bill": known_bill(meter)}


def find(key):
    for meter in bills.load_meters():
        if key_of(meter) == key and meter["provider"] != "line":
            return meter
    raise bills.BillError("this bill was removed")


def save_meters(meters):
    rows = ",\n".join("  " + json.dumps(m, ensure_ascii=False) for m in meters)
    file = bills.HERE / "meters.json"
    draft = file.with_suffix(".tmp")
    draft.write_text(f"[\n{rows}\n]\n" if rows else "[]\n")
    draft.replace(file)


def clean_name(name):
    return " ".join(name.split())[:40]


def add_meter(provider, number, name):
    """Checks the number's format only, so it works when the company's site is down."""
    meter = {"name": clean_name(name), "provider": provider, "reference": number}
    try:
        if provider == "lesco":
            meter["reference"] = " ".join(bills.lesco_parts(meter))
        elif provider == "sngpl":
            meter["reference"] = bills.gas_number(meter)
        else:
            raise bills.BillError("Choose LESCO or Sui Northern.")
    except bills.BillError:
        raise bills.BillError({
            "lesco": "A LESCO reference number has 14 digits, then U or R.",
            "sngpl": "A Sui Northern account ID has 10 or 11 digits.",
        }.get(provider, "Choose LESCO or Sui Northern."))
    meter["name"] = meter["name"] or ("Gas" if provider == "sngpl" else "Electricity")
    with lock:
        meters = bills.load_meters()
        for other in meters:
            if key_of(other) == key_of(meter):
                raise bills.BillError(f"You've already added this number, as {other['name']}.")
        save_meters(meters + [meter])
    return describe(meter)


def remove_meter(key):
    """Saved bills stay on disk, so adding the number again brings them back."""
    with lock:
        save_meters([m for m in bills.load_meters() if key_of(m) != key])
    return {"removed": key}


def reorder(keys, line_above=None):
    """Keep the order the bills were dragged into, and add a separator above one if asked."""
    line = {"name": "", "provider": "line", "reference": secrets.token_hex(4).upper()}
    with lock:
        meters = bills.load_meters()
        meters.sort(key=lambda m: keys.index(key_of(m)) if key_of(m) in keys else len(keys))
        if line_above is not None:
            at = [key_of(m) for m in meters]
            if line_above not in at:
                raise bills.BillError("this bill was removed")
            meters.insert(at.index(line_above), line)
        save_meters([{**m, "place": i} for i, m in enumerate(meters)])
    return {"saved": True} if line_above is None else describe(line)


def mark_paid(key, paid):
    meter = find(key)
    remember(meter, paidMonth=known_bill(meter)["month"] if paid else None)
    return known_bill(meter)


def rename(key, name):
    name = clean_name(name)
    if not name and not key.startswith("line-"):  # a separator can go without a label
        raise bills.BillError("the name can't be empty")
    with lock:
        save_meters([{**m, "name": name} if key_of(m) == key else m for m in bills.load_meters()])
    return {"name": name}


def start_captcha(key):
    meter = find(key)
    image, submit = START[meter["provider"]](meter)
    captcha_id = secrets.token_urlsafe(16)
    with lock:
        for old in [k for k, v in pending.items() if time.monotonic() - v[2] > 600]:
            del pending[old]
        pending[captcha_id] = (meter, submit, time.monotonic())
    return {"id": captcha_id, "image": "data:image/jpeg;base64," + base64.b64encode(image).decode()}


def answer_captcha(captcha_id, code):
    with lock:
        entry = pending.pop(captcha_id, None)
    if not entry:
        raise bills.WrongCode("That code expired. Try this new one.")
    meter, submit, _ = entry
    result = submit(code)
    if meter["provider"] == "lesco":
        details = result.pop("details")
        latest = bills.lesco_latest(meter)
        try:
            result["file"] = save_lesco_bill(meter, latest["month"], details)
        except (OSError, ValueError):
            pass  # the amount and due date are still worth keeping
        remember(meter, **latest, **result, checked=str(date.today()))
    return known_bill(meter)


def save_lesco_bill(meter, month, details):
    page = lesco_page.build(details)
    name = f"{key_of(meter)}-{re.sub(r'[^0-9A-Za-z]', '', month)}.html"
    SAVED.mkdir(exist_ok=True)
    (SAVED / name).write_text(page, encoding="utf-8")
    return name


def find_browser():
    for name in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"):
        for folder in (Path("/Applications"), Path.home() / "Applications"):
            program = folder / f"{name}.app/Contents/MacOS/{name}"
            if program.is_file():
                return program
    raise bills.BillError("Downloading needs Google Chrome on this Mac.")


def bill_pdf(key):
    """The saved bill as a PDF, printed by Chrome in the background."""
    address = known_bill(find(key)).get("file")
    if not address:
        raise bills.BillError("View the bill first, then download it.")
    source = SAVED / re.split("[/=]", address)[-1]
    pdf = source.with_suffix(".pdf")
    if pdf.is_file() and pdf.stat().st_mtime >= source.stat().st_mtime:
        return pdf.read_bytes()
    work = Path(tempfile.mkdtemp(prefix="bills-"))
    try:
        subprocess.run([str(find_browser()), "--headless=new", "--disable-gpu", "--no-first-run",
                        f"--user-data-dir={work / 'profile'}", "--no-pdf-header-footer",
                        "--virtual-time-budget=8000", f"--print-to-pdf={work / 'bill.pdf'}", URL + address],
                       timeout=40, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        content = (work / "bill.pdf").read_bytes()
    except (OSError, subprocess.SubprocessError):
        raise bills.BillError("The PDF couldn't be made. Try again.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    pdf.write_bytes(content)
    return content


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, kind="application/json", status=200, csp=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        self.end_headers()
        self.wfile.write(body)

    def handle_api(self, work):
        try:
            result = work()
            self.reply(result, "application/pdf" if isinstance(result, bytes) else "application/json")
        except bills.WrongCode as e:
            self.reply({"error": str(e), "wrongCode": True}, status=422)
        except bills.Unreachable as e:
            self.reply({"error": str(e), "unreachable": True}, status=502)
        except bills.BillError as e:
            self.reply({"error": str(e)}, status=400)
        except (KeyError, IndexError, TypeError, ValueError) as e:
            self.reply({"error": f"unexpected reply ({type(e).__name__}: {e})"}, status=500)

    def allowed(self):
        """Only answer this Mac's own page, not other websites pointing here."""
        global last_seen
        if self.headers.get("Host") not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}"):
            self.reply({"error": "not allowed"}, status=403)
            return False
        last_seen = time.monotonic()
        return True

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/":
            self.reply((bills.HERE / "app.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/ping":
            self.reply({"app": "bill-checker"})
        elif self.path == "/api/meters":
            self.handle_api(lambda: [describe(m) for m in bills.load_meters()])
        elif re.fullmatch(r"/api/bill/[a-z]+-[0-9A-Z]+(\?refresh)?", self.path):
            key, _, asked = self.path.rsplit("/", 1)[1].partition("?")
            self.handle_api(lambda: refresh_bill(find(key), bool(asked)))
        elif re.fullmatch(r"/api/pdf/[a-z]+-[0-9A-Z]+", self.path):
            key = self.path.rsplit("/", 1)[1]
            self.handle_api(lambda: bill_pdf(key))
        elif re.fullmatch(r"/fonts/GoogleSansFlex-\d+\.ttf", self.path):
            self.reply((bills.HERE / self.path[1:]).read_bytes(), "font/ttf")
        elif self.path in ("/logos/lesco.png", "/logos/sngpl.png"):
            self.reply((bills.HERE / self.path[1:]).read_bytes(), "image/png")
        elif re.fullmatch(r"/bill-details\?bill=lesco-[0-9A-Z]+-[0-9A-Za-z]+\.html", self.path):
            file = SAVED / self.path.split("=", 1)[1]
            if file.is_file():
                # LESCO's code runs sealed off: no access to this app or the internet.
                self.reply(file.read_bytes(), "text/html; charset=utf-8",
                           csp="sandbox allow-scripts allow-modals; default-src 'none'; "
                               "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
                               "font-src data:; connect-src data: blob:")
            else:
                self.reply({"error": "not found"}, status=404)
        elif re.fullmatch(r"/saved/sngpl-[\d-]+\.html", self.path):
            file = SAVED / self.path.rsplit("/", 1)[1]
            if file.is_file():
                # SNGPL's page is someone else's code: keep it away from this app.
                self.reply(file.read_bytes(), "text/html; charset=utf-8",
                           csp="sandbox allow-scripts allow-modals")
            else:
                self.reply({"error": "not found"}, status=404)
        else:
            self.reply({"error": "not found"}, status=404)

    def do_POST(self):
        if not self.allowed():
            return
        if self.headers.get("Content-Type") != "application/json":
            self.reply({"error": "not allowed"}, status=403)
            return
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def work():
            body = json.loads(raw)
            if self.path == "/api/captcha":
                return start_captcha(str(body["meter"]))
            if self.path == "/api/answer":
                return answer_captcha(body["id"], str(body["code"]).strip())
            if self.path == "/api/paid":
                return mark_paid(str(body["meter"]), bool(body["paid"]))
            if self.path == "/api/rename":
                return rename(str(body["meter"]), str(body["name"]))
            if self.path == "/api/add":
                return add_meter(str(body["provider"]), str(body["number"]), str(body["name"]))
            if self.path == "/api/remove":
                return remove_meter(str(body["meter"]))
            if self.path == "/api/order":
                return reorder([str(key) for key in body["meters"]])
            if self.path == "/api/line":
                return reorder([str(key) for key in body["meters"]], str(body["above"]))
            raise bills.BillError("not found")

        self.handle_api(work)


def already_running():
    try:
        with urllib.request.urlopen(f"{URL}/api/ping", timeout=2) as res:
            return json.load(res).get("app") == "bill-checker"
    except (OSError, ValueError):
        return False


def main():
    show = "--no-open" not in sys.argv
    if already_running():
        if show:
            webbrowser.open(URL)
        return
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Bills is open at {URL}\nIt stops by itself after you close the page.")
    if show:
        webbrowser.open(URL)
    try:
        while time.monotonic() - last_seen < IDLE_SECONDS:
            time.sleep(5)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
