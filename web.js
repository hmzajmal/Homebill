// The web app's stand-in for app.py: the same requests, but everything is kept in this browser.
const KEY = "homebill";
function read() { try { return { meters: [], bills: {}, ...JSON.parse(localStorage.getItem(KEY)) }; } catch { return { meters: [], bills: {} }; } }
function change(edit) {
  const all = read(), out = edit(all);
  try { localStorage.setItem(KEY, JSON.stringify(all)); } catch { throw new Error("This browser isn't letting Homebill save. Turn off private browsing and try again."); }
  return out;
}

// Whole bills are too big for localStorage, so they go in the browser's database.
function pages(mode, work) {
  return new Promise((done, fail) => {
    const open = indexedDB.open(KEY, 1);
    open.onupgradeneeded = () => open.result.createObjectStore("pages");
    open.onerror = () => fail(open.error);
    open.onsuccess = () => {
      const db = open.result, deal = db.transaction("pages", mode), ask = work(deal.objectStore("pages"));
      deal.oncomplete = () => { db.close(); done(ask.result); };
      deal.onerror = deal.onabort = () => { db.close(); fail(deal.error); };
    };
  });
}
export const page = id => pages("readonly", s => s.get(id));

const keyOf = m => `${m.provider}-${m.reference.replace(/[^0-9A-Z]/g, "")}`;
function billOf(all, id) {
  const { paidMonth, ...bill } = all.bills[id] || {};
  return { ...bill, paid: !!bill.month && paidMonth === bill.month };
}
function describe(all, m) {
  const id = keyOf(m);
  if (m.provider === "line") return { ...m, id, line: true, bill: {} };
  const [batch, sub, ref, ru] = m.reference.split(" ");
  return { ...m, id, bill: billOf(all, id), site: m.provider === "lesco" ? `https://ebill.lesco.gov.pk/checkbill?ref=${batch}${sub}${ref}&ru=${ru}`
    : `https://www.sngpl.com.pk/login.jsp?mdids=85&consumer=${m.reference}` };
}
function remember(all, id, bill) {           // a new month clears the paid mark; the name stays
  const old = all.bills[id] || {};
  all.bills[id] = bill.month === old.month ? { ...old, ...bill } : { ...(old.person && { person: old.person }), ...bill };
}
const tidy = name => String(name).split(/\s+/).filter(Boolean).join(" ").slice(0, 40);
function find(all, id) {
  const m = all.meters.find(m => keyOf(m) === id);
  if (!m) throw new Error("this bill was removed");
  return m;
}
function arrange(all, ids) {
  const at = m => { const i = ids.indexOf(keyOf(m)); return i < 0 ? 1e9 : i; };
  all.meters.sort((a, b) => at(a) - at(b));
}
const number = all => all.meters.forEach((m, i) => m.place = i);

async function ask(path, body) {
  let res, data;
  try { res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch { throw Object.assign(new Error("You seem to be offline. Check your internet and try again."), { stopped: true }); }
  try { data = await res.json(); } catch { throw Object.assign(new Error("no reply"), { unreachable: true }); }
  if (!res.ok) throw Object.assign(new Error(data.error), data);
  return data;
}

let waiting = null;                          // the code being typed: { id, meter, session }
const actions = {
  meters: () => { const all = read(); return all.meters.map(m => describe(all, m)); },
  add: ({ provider, number: typed, name }) => change(all => {
    const digits = typed.replace(/\D/g, ""), gas = provider === "sngpl", ru = /R\s*$/i.test(typed) ? "R" : "U";
    if (gas ? !/^\d{10,11}$/.test(digits) : digits.length !== 14) throw new Error(gas ? "A Sui Northern account ID has 10 or 11 digits." : "A LESCO reference number has 14 digits, then U or R.");
    const m = { name: tidy(name) || (gas ? "Gas" : "Electricity"), provider, reference: gas ? digits : [digits.slice(0, 2), digits.slice(2, 7), digits.slice(7), ru].join(" ") };
    const other = all.meters.find(o => keyOf(o) === keyOf(m));
    if (other) throw new Error(`You've already added this number, as ${other.name}.`);
    all.meters.push(m);
    navigator.storage?.persist?.();          // ask the browser not to clear the bills when it is short of space
    return describe(all, m);
  }),
  remove: async ({ meter }) => {
    change(all => { all.meters = all.meters.filter(m => keyOf(m) !== meter); delete all.bills[meter]; });
    await pages("readwrite", s => s.delete(meter)).catch(() => {});
    return { removed: meter };
  },
  order: ({ meters }) => change(all => { arrange(all, meters); number(all); return { saved: true }; }),
  line: ({ meters, above }) => change(all => {
    const line = { name: "", provider: "line", reference: [...crypto.getRandomValues(new Uint8Array(4))].map(n => n.toString(16).padStart(2, "0")).join("").toUpperCase() };
    arrange(all, meters);
    all.meters.splice(all.meters.indexOf(find(all, above)), 0, line); number(all);
    return describe(all, line);
  }),
  rename: ({ meter, name }) => change(all => {
    const m = find(all, meter);
    name = tidy(name);
    if (!name && m.provider !== "line") throw new Error("the name can't be empty");
    m.name = name;
    return { name };
  }),
  paid: ({ meter, paid }) => change(all => { const b = all.bills[meter]; b.paidMonth = paid ? b.month : null; return billOf(all, meter); }),
  amount: ({ meter, amount, due }) => change(all => {        // electricity: typed in from LESCO's page
    find(all, meter);
    const [y, mo, d] = due.split("-"), issued = new Date(y, mo - 1, d - 20);     // a bill is for the month it came out, about 20 days before it is due
    remember(all, meter, { amount, due, month: issued.toLocaleDateString("en-US", { month: "short" }) + " " + issued.getFullYear() });
    return billOf(all, meter);
  }),
  captcha: async ({ meter }) => {
    find(read(), meter);
    const { session, image } = await ask("/api/gas-code", {});
    waiting = { id: crypto.randomUUID(), meter, session };
    return { id: waiting.id, image };
  },
  answer: async ({ id, code }) => {
    const mine = waiting;
    waiting = null;
    if (!mine || mine.id !== id) throw Object.assign(new Error("That code expired. Try this new one."), { wrongCode: true });
    const got = await ask("/api/gas-bill", { number: find(read(), mine.meter).reference, code, session: mine.session, letters: read().letters });
    let file = true;
    await pages("readwrite", s => s.put(got.page, mine.meter)).catch(() => { file = false; });
    return change(all => { find(all, mine.meter); all.letters = got.letters; remember(all, mine.meter, { ...got.bill, file }); return billOf(all, mine.meter); });
  },
};
export async function api(path, body) {
  const [, , action, id] = path.split("?")[0].split("/");
  return action === "bill" ? billOf(read(), id) : actions[action](body);
}
