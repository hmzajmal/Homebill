// Temporary test: does LESCO answer from this Vercel region? Looks up no bill.
export const config = { runtime: "edge", regions: ["sin1"] };
export default async function handler() {
  const start = Date.now(); let out;
  try { const res = await fetch("https://ebill.lesco.gov.pk/checkbill", { signal: AbortSignal.timeout(15000) }); out = { status: res.status, bytes: (await res.arrayBuffer()).byteLength }; }
  catch (e) { out = { error: e.name + ": " + e.message }; }
  return new Response(JSON.stringify({ region: process.env.VERCEL_REGION, ...out, seconds: (Date.now() - start) / 1000 }), { headers: { "Content-Type": "application/json", "Cache-Control": "public, s-maxage=86400" } });
}
