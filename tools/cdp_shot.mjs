// Waits on a Chrome started with --remote-debugging-port, then saves a screenshot and the console lines.
// Usage: node tools/cdp_shot.mjs <port> <seconds> <out.png> <out.log> [<out2.png>]   (Node 22+: built-in WebSocket)
// With out2.png: after the first screenshot, clicks the middle of the page, presses Enter and Space, waits 8 s and
// takes a second screenshot (does the game react to input?).
import { writeFileSync } from "node:fs";

const [port, seconds, png, logFile, png2] = process.argv.slice(2);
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
let shot = await send("Page.captureScreenshot", { format: "png" });
if (!shot.result) {
  // the page navigated or opened another tab: take the screenshot of the newest page
  try {
    const pages = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).filter((t) => t.type === "page");
    const w2 = new WebSocket(pages[0].webSocketDebuggerUrl);
    await new Promise((r, j) => { w2.onopen = r; w2.onerror = j; });
    shot = await new Promise((r) => { w2.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id === 1) r(m); };
      w2.send(JSON.stringify({ id: 1, method: "Page.captureScreenshot", params: { format: "png" } })); });
    w2.close();
  } catch (e) { lines.push("screenshot: " + e); }
}
if (shot.result) writeFileSync(png, Buffer.from(shot.result.data, "base64"));
if (png2 && shot.result) {
  const m = await send("Runtime.evaluate", { expression: "JSON.stringify([innerWidth, innerHeight])", returnByValue: true });
  const [w, h] = JSON.parse(m.result?.result?.value ?? "[960,720]");
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"])
    await send("Input.dispatchMouseEvent", { type, x: w / 2, y: h / 2, button: "left", clickCount: 1 });
  await sleep(3000);
  for (const [key, code, kc] of [["Enter", "Enter", 13], [" ", "Space", 32]]) {
    await send("Input.dispatchKeyEvent", { type: "keyDown", key, code, windowsVirtualKeyCode: kc, text: key === " " ? " " : "\r" });
    await sleep(150);
    await send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: kc });
    await sleep(1000);
  }
  await sleep(8000);
  const s2 = await send("Page.captureScreenshot", { format: "png" });
  if (s2.result) writeFileSync(png2, Buffer.from(s2.result.data, "base64"));
}
writeFileSync(logFile, lines.join("\n"));
ws.close();
process.exit(0);
