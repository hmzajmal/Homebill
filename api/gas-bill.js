// One gas bill, for the code the person typed.
const { visit, handler, readBill, selfContained, Problem } = require("./_sngpl");
module.exports = handler(async ({ number, code, session, letters }) => {
  if (!/^\d{10,11}$/.test(number)) throw new Problem("A Sui Northern account ID has 10 or 11 digits.");
  if (typeof session !== "string" || !/^[\x21-\x7e]+(; [\x21-\x7e]+)*$/.test(session) || session.length > 2000) throw new Problem("That code expired. Try this new one.", { wrongCode: true });
  code = String(code || "").trim().slice(0, 10);
  // The picture shows capitals, but the site doesn't say which case it wants: try one, then the other.
  const cases = letters === "small" ? ["small", "capital"] : ["capital", "small"];
  for (const kind of cases) {
    const typed = kind === "capital" ? code.toUpperCase() : code.toLowerCase();
    const page = (await visit("viewbill", session, { proc: "viewbill", consumer: number, contype: "NewCon", txtCaptcha: typed })).body.toString("utf8");
    if (page.trim() === "Invalid Captcha") { if (code.toUpperCase() === code.toLowerCase()) break; continue; }
    if (!page.includes("<")) throw new Problem(page.trim() || "bill is not available for this consumer");
    return { letters: kind, bill: readBill(page), page: await selfContained(page, session) };
  }
  throw new Problem("Wrong code, try again.", { wrongCode: true });
});
module.exports.config = { maxDuration: 60 };
