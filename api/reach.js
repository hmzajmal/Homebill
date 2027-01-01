// Temporary test: do both companies answer from Vercel? Looks up no bill.
const SITES = { lesco: "https://ebill.lesco.gov.pk/checkbill", sngpl: "https://www.sngpl.com.pk/login.jsp?mdids=85" };
async function ask(url) {
  const start = Date.now(), seconds = () => (Date.now() - start) / 1000;
  try {
    const res = await fetch(url, { signal: AbortSignal.timeout(8000) });
    return { status: res.status, bytes: (await res.arrayBuffer()).byteLength, seconds: seconds() };
  } catch (e) { return { error: `${e.name}: ${e.message} ${e.cause?.code || ""}`.trim(), seconds: seconds() }; }
}
module.exports = async (req, res) => {
  const [lesco, sngpl] = await Promise.all([ask(SITES.lesco), ask(SITES.sngpl)]);
  res.setHeader("Cache-Control", "public, s-maxage=86400");
  res.status(200).json({ region: process.env.VERCEL_REGION, lesco, sngpl });
};
