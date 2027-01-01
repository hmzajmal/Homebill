"""Turn the bill data LESCO returned into one HTML file, drawn by LESCO's own page code.

The code, pictures and data are all inside the file, so the bill looks exactly
as it does on LESCO's website and still opens when that website is down.
It must be served at the path /bill-details, which is the page LESCO's code shows there.
"""
import base64
import html
import json
import re
import urllib.parse
import urllib.request

SITE = "https://ebill.lesco.gov.pk"
TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "svg": "image/svg+xml",
         "webp": "image/webp", "gif": "image/gif", "woff2": "font/woff2", "woff": "font/woff", "ttf": "font/ttf"}

# Stands in for the browser storage and the bill request LESCO's code expects.
SHIM = """
const bill = JSON.parse(document.getElementById('saved-bill').textContent);
for (const name of ['sessionStorage', 'localStorage']) {
  const data = new Map(name === 'sessionStorage' ? [['bill_accessToken', 'saved']] : []);
  Object.defineProperty(window, name, { value: {
    getItem: k => data.has(k) ? data.get(k) : null, setItem: (k, v) => data.set(k, String(v)),
    removeItem: k => data.delete(k), clear: () => data.clear() } });
}
const realFetch = window.fetch.bind(window);
window.fetch = async (what, options) => String(what.url || what).includes('/api/v1/bill/details')
  ? new Response(JSON.stringify(bill), { headers: { 'Content-Type': 'application/json' } })
  : realFetch(what, options);
delete window.XMLHttpRequest;
"""


def get(path):
    url = urllib.parse.urljoin(SITE + "/", path)
    if not url.startswith(SITE + "/"):
        raise ValueError("not a LESCO address")
    with urllib.request.urlopen(urllib.parse.quote(url, safe=":/?&=%+,"), timeout=20) as res:
        return res.read(), res.headers.get_content_type()


def data_uri(path):
    content, kind = get(path)
    if kind.startswith("text/"):  # the site answers unknown files with its home page
        raise ValueError("not a picture")
    return f"data:{kind};base64,{base64.b64encode(content).decode()}"


def with_assets(text):
    """Swap every /assets/ picture or font for its contents."""
    done = {}

    def swap(m):
        path = m.group()
        if path not in done:
            try:
                done[path] = data_uri(path)
            except (OSError, ValueError):
                done[path] = path
        return done[path]

    return re.sub(rf"/assets/[^`\"'()<>]+?\.(?:{'|'.join(TYPES)})\b", swap, text)


def build(details):
    """Raises OSError or ValueError if LESCO's page can't be fetched or has changed."""
    home = get("checkbill")[0].decode("utf-8")
    script = re.search(r'src="(/assets/[^"]+\.js)"', home)
    styles = re.findall(r'href="(/assets/[^"]+\.css)"', home)
    if not script:
        raise ValueError("LESCO's page has changed")
    code = get(script.group(1))[0].decode("utf-8")
    if "/api/v1/bill/details" not in code or "/bill-details" not in code:
        raise ValueError("LESCO's page has changed")
    css = "\n".join(get(s)[0].decode("utf-8") for s in styles)

    details = json.loads(json.dumps(details))
    bill = details.get("bill") or {}
    if isinstance(bill.get("meterImages"), list):  # the meter photos
        photos = []
        for photo in bill["meterImages"]:
            try:
                photos.append(data_uri(photo))
            except (OSError, ValueError, AttributeError, TypeError):
                pass
        bill["meterImages"] = photos

    def inside_script(text):
        return re.sub(r"</(script)", r"<\\/\1", text, flags=re.I)

    saved = json.dumps(details).replace("<", "\\u003c")
    title = html.escape(f"LESCO bill {bill.get('billMonth', '')}".strip())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>
<style>{with_assets(css)}</style>
<style>/* The app has its own Download and Close. */
#bill-toolbar {{ display: none !important; }}
.bill-container {{ max-width: none !important; width: fit-content; }}</style>
<script type="application/json" id="saved-bill">{saved}</script>
<script>{SHIM}</script></head>
<body><div id="root"></div>
<script type="module">{inside_script(with_assets(code))}</script></body></html>"""
