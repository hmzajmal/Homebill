// Talks to Sui Northern for the web app. Nothing is stored here: the session goes back to the person's own browser.
const SITE = "https://www.sngpl.com.pk";

class Problem extends Error { constructor(message, extra = {}) { super(message); this.extra = extra; } }

async function visit(path, session = "", form) {
  let res;
  try {
    res = await fetch(new URL(path, SITE + "/"), {
      method: form ? "POST" : "GET", body: form && new URLSearchParams(form),
      headers: session ? { Cookie: session } : {}, signal: AbortSignal.timeout(20000),
    });
    if (!res.ok) throw new Error("status " + res.status);
    return { body: Buffer.from(await res.arrayBuffer()), session: join(session, res.headers.getSetCookie()) };
  } catch { throw new Problem("Sui Northern isn't responding.", { unreachable: true }); }
}
function join(session, fresh) {              // old cookies, replaced by any new ones
  const all = new Map([...session.split("; "), ...fresh.map(c => c.split(";")[0])].filter(c => c.includes("=")).map(c => [c.slice(0, c.indexOf("=")), c]));
  return [...all.values()].join("; ");
}
function handler(work) {                     // only Homebill's own page may use these
  return async (req, res) => {
    res.setHeader("Cache-Control", "no-store");
    let host;
    try { host = new URL(req.headers.origin).host; } catch { /* no origin */ }
    if (req.method !== "POST" || host !== req.headers.host) return res.status(403).json({ error: "Not allowed" });
    try { res.status(200).json(await work(req.body || {})); }
    catch (e) {
      if (!(e instanceof Problem)) console.error(e.name);      // never the bill or the number
      res.status(400).json(e instanceof Problem ? { error: e.message, ...e.extra } : { error: "Something went wrong. Try again." });
    }
  };
}

const ENTITIES = { nbsp: "\u00a0", amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };
const plain = t => t.replace(/&(?:#(\d+)|#x([\da-f]+)|(\w+));/gi, (all, dec, hex, name) =>
  dec || hex ? String.fromCodePoint(Math.min(0x10ffff, parseInt(dec || hex, dec ? 10 : 16))) : ENTITIES[name.toLowerCase()] ?? all);

function person(name) {
  const own = plain(name || "").split(/\b[WSDC]\s*\/\s*O\b/i)[0].split(/\s+/).filter(Boolean).join(" ");
  return own.toLowerCase().replace(/(^|[^a-z])([a-z])/g, (_, before, letter) => before + letter.toUpperCase()).slice(0, 40);
}
function readBill(page) {                    // month, amounts and due date, or nothing when unsure
  const name = page.match(/>\s*Name:?\s*<\/td>(?:\s*<td[^>]*header-td-ur[^>]*>[^<]*<\/td>)?\s*<td[^>]*>([^<]*)<\/td>/);
  const out = { person: person(name && name[1]) };
  const text = plain(page.replace(/<(script|style)\b.*?<\/\1>|<!--.*?-->|<[^>]+>/gis, " "));
  const amount = "(?<![\\d.,/-])(\\d{1,3}(?:,\\d{3})+|\\d+)(?![\\d.,/-])";
  const month = text.match(/\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4}\b/);
  // The payment slip at the bottom reads: amount, amount after due date, due date.
  const slip = [...text.matchAll(new RegExp(`${amount}\\D+${amount}\\D+(\\d{2}-\\d{2}-\\d{4})`, "g"))].pop();
  if (!month || !slip) return out;
  const [, now, late, due] = slip, value = v => Number(v.replace(/,/g, ""));
  // The real figures are printed at the top of the bill as well as on the slip.
  const twice = [now, late, due].every(v => [...text.matchAll(new RegExp(`(?<![\\d.,/-])${v}(?![\\d.,/-])`, "g"))].length >= 2);
  return twice && value(now) <= value(late) ? { ...out, month: month[0], amount: now, late, due } : out;
}

async function selfContained(page, session) {  // Sui Northern's pictures don't load outside its own site, so put them in the page
  const files = new Map();
  const get = url => { if (!files.has(url)) files.set(url, visit(url, session).then(r => r.body, () => null)); return files.get(url); };
  const local = (url, base) => { try { const u = new URL(plain(url.trim()), base); return u.origin === SITE ? u.href : null; } catch { return null; } };
  const swap = async (text, pattern, make) => {
    const found = [...text.matchAll(pattern)], made = await Promise.all(found.map(make));
    let out = "", at = 0;
    found.forEach((m, i) => { out += text.slice(at, m.index) + made[i]; at = m.index + m[0].length; });
    return out + text.slice(at);
  };
  const dataUri = async url => {
    const b = await get(url);
    if (!b) return url;                      // one missing picture shouldn't lose the bill
    const head = b.subarray(0, 4).toString("latin1");
    const kind = head === "\x89PNG" ? "image/png" : head.startsWith("GIF") ? "image/gif" : b.subarray(0, 500).includes("<svg") ? "image/svg+xml"
      : head === "wOF2" ? "font/woff2" : head === "wOFF" ? "font/woff" : "image/jpeg";
    return `data:${kind};base64,${b.toString("base64")}`;
  };
  const cssUrls = (css, base) => swap(css, /url\(\s*(["']?)(?!data:)([^"')]+)\1\s*\)/g, async m => { const u = local(m[2], base); return u ? `url("${await dataUri(u)}")` : m[0]; });
  page = await cssUrls(page, SITE + "/");
  page = await swap(page, /<link\b[^>]*>/gi, async m => {
    const href = /stylesheet/i.test(m[0]) && m[0].match(/href\s*=\s*["']([^"']+)/i), url = href && local(href[1], SITE + "/"), css = url && await get(url);
    return css ? `<style>${await cssUrls(css.toString("utf8"), url)}</style>` : m[0];
  });
  return swap(page, /(<img\b[^>]*?\bsrc\s*=\s*)(["'])(?!data:)(.*?)\2/gis, async m => { const u = local(m[3], SITE + "/"); return u ? m[1] + m[2] + await dataUri(u) + m[2] : m[0]; });
}
module.exports = { visit, handler, readBill, selfContained, Problem };
