// Waits on a Chrome started with --remote-debugging-port, then saves a screenshot and the console lines.
// Usage: node tools/cdp_shot.mjs <port> <seconds> <out.png> <out.log>   (Node 22+: built-in WebSocket)
import { writeFileSync } from "node:fs";

const [port, seconds, png, logFile] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let page;
for (let i = 0; i < 50 && !page; i++) {
  try {
    const list = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
    page = list.find((t) => t.type === "page");
  } catch { /* Chrome still starting */ }
  if (!page) await sleep(200);
}
if (!page) { console.error("no page"); process.exit(2); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
let id = 0;
const waits = new Map();
const lines = [];
ws.onmessage = (e) => {
  const m = JSON.parse(e.data);
  if (m.id && waits.has(m.id)) { waits.get(m.id)(m); waits.delete(m.id); }
  if (m.method === "Runtime.consoleAPICalled")
    lines.push(m.params.type + ": " + m.params.args.map((a) => a.value ?? a.description ?? "").join(" "));
  if (m.method === "Runtime.exceptionThrown")
    lines.push("exception: " + (m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text));
};
const send = (method, params = {}) => new Promise((r) => { const n = ++id; waits.set(n, r); ws.send(JSON.stringify({ id: n, method, params })); });
await send("Runtime.enable");
await sleep(Number(seconds) * 1000);
const shot = await send("Page.captureScreenshot", { format: "png" });
if (shot.result) writeFileSync(png, Buffer.from(shot.result.data, "base64"));
writeFileSync(logFile, lines.join("\n"));
ws.close();
process.exit(0);
