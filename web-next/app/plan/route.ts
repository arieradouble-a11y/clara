// Serve the shared, self-contained reader through Next's existing API proxy.
// One implementation keeps the two Clara surfaces behaviorally identical.
export const dynamic = "force-dynamic";

export async function GET(): Promise<Response> {
  const base = process.env.CLARA_API ?? "http://127.0.0.1:8000";
  const upstream = await fetch(`${base}/plan`, { cache: "no-store" });
  if (!upstream.ok) {
    return new Response("Clara backend unavailable", { status: 502 });
  }
  const html = (await upstream.text()).replace('const API_BASE = "";', 'const API_BASE = "/api/clara";');
  return new Response(html, { headers: { "Content-Type": "text/html; charset=utf-8" } });
}
