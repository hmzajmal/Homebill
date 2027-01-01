#!/usr/bin/env python3
"""Check utility bills from the terminal (app.py is the app version).
Meters are listed in meters.json.

  python3 bills.py          LESCO amount, month and status, then the gas bill
  python3 bills.py --full   also LESCO due date and late amount

SNGPL always asks for a captcha, and LESCO does with --full: the image opens
and you type the code (or press Enter to skip that bill).
"""
import argparse
import base64
import html
import http.cookiejar
import json
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
LESCO = "https://ebill.lesco.gov.pk/api/v1"
SNGPL = "https://www.sngpl.com.pk"


class BillError(Exception):
    pass


class WrongCode(BillError):
    pass


class Unreachable(BillError):
    pass


def request(url, body=None, token=None):
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        try:
            message = json.load(e).get("message")
        except (ValueError, AttributeError):
            message = None
        raise BillError(message or f"website returned error {e.code}")
    except ValueError:
        raise BillError("website sent an unexpected reply (it may have changed)")
    except OSError as e:
        raise Unreachable(f"could not reach the website ({e})")


def ask_captcha(image, name):
    """Open the captcha image and return the code the user types."""
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
        f.write(image)
    try:
        subprocess.run(["open", f.name], check=True)
        answer = input(f"{name}: type the code in the image (Enter to skip): ").strip()
    except EOFError:
        answer = ""
    finally:
        Path(f.name).unlink()
    if not answer:
        raise BillError("skipped, no captcha code typed")
    return answer


def with_captcha(start, meter):
    """Let the user try up to 3 captcha codes. start() returns (image, submit)."""
    for _ in range(3):
        image, submit = start(meter)
        try:
            return submit(ask_captcha(image, meter["name"]))
        except WrongCode as e:
            print(f"  {e}")
    raise BillError("captcha failed 3 times")


def number(value):
    return float(str(value or 0).replace(",", ""))


def person(name):
    """The customer's name as printed on the bill, without "W/O …": JANE DOE W/O JOHN DOE -> Jane Doe."""
    name = re.split(r"\b[SWDC]\s*/\s*O\b", html.unescape(name or ""), flags=re.I)[0]
    return " ".join(name.split()).title()[:40]


def lesco_parts(meter):
    m = re.fullmatch(r"(\d{2})(\d{5})(\d{7})([UR]?)", re.sub(r"\s", "", meter["reference"]).upper())
    if not m:
        raise BillError("reference should be 14 digits followed by U or R")
    batch, sub, ref, ru = m.groups()
    return batch, sub, ref, ru or "U"


def lesco_lookup(meter):
    batch, sub, ref, ru = lesco_parts(meter)
    found = request(f"{LESCO}/bill/lookup",
                    {"batchNo": batch, "subDiv": sub, "refNo": ref, "ru": ru})
    return found["lookupId"]


def lesco_latest(meter):
    """Amount, month and status: LESCO shows these without a captcha."""
    query = urllib.parse.urlencode({"lookupId": lesco_lookup(meter)})
    latest = request(f"{LESCO}/bill/last-payment?{query}").get("lastPayment")
    if not latest:
        raise BillError("no amount available")
    return {"amount": latest["amount"], "month": latest["month"], "status": latest["status"]}


def lesco_start(meter):
    """Due date and late amount: these need a captcha."""
    lookup_id = lesco_lookup(meter)
    captcha = request(f"{LESCO}/captcha?" + urllib.parse.urlencode({"lookupId": lookup_id}))
    image = base64.b64decode(captcha["imageBase64"].split(",", 1)[1])

    def submit(code):
        try:
            token = request(f"{LESCO}/captcha/verify", {
                "lookupId": lookup_id, "captchaId": captcha["captchaId"], "answer": code.strip().upper(),
            })["accessToken"]
        except BillError as e:
            raise WrongCode(str(e))
        details = request(f"{LESCO}/bill/details", {}, token)
        bill = details.get("bill") or {}
        if not bill.get("dueDate"):
            raise BillError("the bill came back without a due date")
        late = bill.get("covid19PayableGross") or number(bill.get("netBill")) + number(bill.get("gstOnLps"))
        return {"due": bill["dueDate"], "late": late, "person": person(bill.get("customerName")), "details": details}

    return image, submit


def lesco(meter, full):
    result = lesco_latest(meter)
    if full:
        result.update(with_captcha(lesco_start, meter))
    return result


def read_gas_bill(page):
    """Pull month, amounts and due date out of the bill, or {} if unsure."""
    text = re.sub(r"<(script|style)\b.*?</\1>|<!--.*?-->|<[^>]+>", " ", page, flags=re.S | re.I)
    text = html.unescape(text)
    amount, day = r"(?<![\d.,/-])(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,/-])", r"(\d{2}-\d{2}-\d{4})"
    month = re.search(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4}\b", text)
    # The payment slip at the bottom reads: amount, amount after due date, due date.
    slips = re.findall(rf"{amount}\D+{amount}\D+{day}", text)
    if not month or not slips:
        return {}
    now, late, due = slips[-1]
    # The real figures are printed at the top of the bill as well as on the slip.
    printed_twice = all(len(re.findall(rf"(?<![\d.,/-]){v}(?![\d.,/-])", text)) >= 2
                        for v in (now, late, due))
    if not printed_twice or int(now.replace(",", "")) > int(late.replace(",", "")):
        return {}
    return {"month": month.group(), "amount": now, "late": late, "due": due}


def gas_number(meter):
    consumer = re.sub(r"\s", "", meter["reference"])
    if not re.fullmatch(r"\d{10,11}", consumer):
        raise BillError("consumer number should be 10 or 11 digits")
    return consumer


def sngpl_last(meter):
    """The newest gas bill already saved on this Mac, or {}."""
    files = sorted((HERE / "saved").glob(f"sngpl-{gas_number(meter)}-*.html"))
    if not files:
        return {}
    page = files[-1].read_text(encoding="utf-8")
    name = re.search(r">\s*Name:?\s*</td>(?:\s*<td[^>]*header-td-ur[^>]*>[^<]*</td>)?\s*<td[^>]*>([^<]*)</td>", page)
    return {"file": files[-1], "checked": files[-1].stem[-10:], "person": person(name and name.group(1)),
            **read_gas_bill(page)}


def self_contained(page, fetch):
    """Put SNGPL's styles and images inside the page.

    SNGPL blocks them from loading outside its own site, which jumbles the bill.
    """
    def data_uri(url):
        try:
            content = fetch(url)
        except BillError:
            return url  # one missing picture shouldn't lose the bill
        kind = ("image/png" if content.startswith(b"\x89PNG") else
                "image/gif" if content.startswith(b"GIF") else
                "image/svg+xml" if b"<svg" in content[:500] else
                "font/woff2" if content.startswith(b"wOF2") else
                "font/woff" if content.startswith(b"wOFF") else "image/jpeg")
        return f"data:{kind};base64,{base64.b64encode(content).decode()}"

    def local(url, base):
        url = urllib.parse.urljoin(base, html.unescape(url.strip()))
        return url if url.startswith(f"{SNGPL}/") else None

    def css_urls(css, base):
        def swap(m):
            url = local(m.group(2), base)
            return f'url("{data_uri(url)}")' if url else m.group()
        return re.sub(r"""url\(\s*(["']?)(?!data:)([^"')]+)\1\s*\)""", swap, css)

    def style(m):
        href = re.search(r"""href\s*=\s*["']([^"']+)""", m.group(), re.I)
        url = href and "stylesheet" in m.group().lower() and local(href.group(1), f"{SNGPL}/")
        if not url:
            return m.group()
        try:
            css = fetch(url).decode("utf-8", "replace")
        except BillError:
            return m.group()
        return f"<style>{css_urls(css, url)}</style>"

    def image(m):
        url = local(m.group(3), f"{SNGPL}/")
        return f"{m.group(1)}{m.group(2)}{data_uri(url)}{m.group(2)}" if url else m.group()

    page = css_urls(page, f"{SNGPL}/")
    page = re.sub(r"<link\b[^>]*>", style, page, flags=re.I)
    return re.sub(r"""(<img\b[^>]*?\bsrc\s*=\s*)(["'])(?!data:)(.*?)\2""", image, page, flags=re.I | re.S)


def sngpl_start(meter):
    consumer = gas_number(meter)
    # The captcha is tied to the session cookie, so one opener makes every call.
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def fetch(path, form=None):
        data = None if form is None else urllib.parse.urlencode(form).encode()
        try:
            with opener.open(urllib.parse.urljoin(f"{SNGPL}/", path), data=data, timeout=40) as res:
                return res.read()
        except OSError as e:
            raise Unreachable(f"could not reach the website ({e})")

    def submit(code):
        # The picture shows capitals, but the site doesn't say which case it wants. So the code
        # the person typed is sent in one case, then the other, and the one that works is kept.
        code = code.strip()
        note = HERE / "saved" / "sngpl-code-case.txt"
        first = note.read_text().strip() if note.is_file() else "capital"
        for case in ("capital", "small") if first == "capital" else ("small", "capital"):
            typed = code.upper() if case == "capital" else code.lower()
            page = fetch("viewbill", {"proc": "viewbill", "consumer": consumer,
                                      "contype": "NewCon", "txtCaptcha": typed}).decode("utf-8", "replace")
            if page.strip() != "Invalid Captcha":
                break
            if code.upper() == code.lower():  # only numbers, so there is no other case
                raise WrongCode("Wrong code, try again.")
        else:
            raise WrongCode("Wrong code, try again.")
        if "<" not in page:  # errors come back as one plain sentence
            raise BillError(page.strip() or "bill is not available for this consumer")
        saved = HERE / "saved" / f"sngpl-{consumer}-{date.today()}.html"
        saved.parent.mkdir(exist_ok=True)
        note.write_text(case)
        saved.write_text(self_contained(page, fetch), encoding="utf-8")
        return sngpl_last(meter)

    fetch("login.jsp?mdids=85")
    return fetch("captcha-image.jpg"), submit


def sngpl(meter, full):
    result = with_captcha(sngpl_start, meter)
    subprocess.run(["open", str(result["file"])], check=True)
    return result


# Add another company by writing a function like lesco() and listing it here.
PROVIDERS = {"lesco": lesco, "sngpl": sngpl}


def load_meters():
    try:
        return json.loads((HERE / "meters.json").read_text())
    except FileNotFoundError:
        return []


def rupees(value):
    try:
        return f"Rs {number(value):,.0f}"
    except ValueError:
        return f"Rs {value}"


def main():
    parser = argparse.ArgumentParser(description="Check utility bills.")
    parser.add_argument("--full", action="store_true", help="include due date (asks for captcha)")
    args = parser.parse_args()

    failed = False
    for meter in load_meters():
        if meter["provider"] == "line":  # a separator between homes, not a bill
            continue
        label = f"{meter['name']} ({meter['provider'].upper()} {meter['reference']})"
        try:
            if meter["provider"] not in PROVIDERS:
                raise BillError(f"provider '{meter['provider']}' is not supported yet")
            bill = PROVIDERS[meter["provider"]](meter, args.full)
        except (BillError, KeyError) as e:
            failed = True
            print(f"{label}\n  ERROR: {e}\n")
            continue
        print(label)
        if "amount" in bill:
            status = f", {bill['status']}" if "status" in bill else ""
            print(f"  {bill['month']}: {rupees(bill['amount'])}{status}")
        if "due" in bill:
            print(f"  Due {bill['due']}, {rupees(bill['late'])} after that")
        if "file" in bill:
            print(f"  Bill opened, saved to {bill['file']}")
        print()
    sys.exit(failed)


if __name__ == "__main__":
    main()
