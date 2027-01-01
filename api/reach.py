"""Temporary test: do both companies answer from Vercel? Looks up no bill."""
import json
import os
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

SITES = {"lesco": "https://ebill.lesco.gov.pk/checkbill",
         "sngpl": "https://www.sngpl.com.pk/login.jsp?mdids=85"}


def ask(url):
    start = time.time()
    try:
        with urllib.request.urlopen(url, timeout=20) as res:
            out = {"status": res.status, "bytes": len(res.read(200000))}
    except urllib.error.HTTPError as e:
        out = {"status": e.code}
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {e}"[:200]}
    return {**out, "seconds": round(time.time() - start, 1)}


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"region": os.environ.get("VERCEL_REGION"), **{k: ask(u) for k, u in SITES.items()}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "public, s-maxage=86400")
        self.end_headers()
        self.wfile.write(body)
