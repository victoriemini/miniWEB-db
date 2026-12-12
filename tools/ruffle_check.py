#!/usr/bin/env python3
"""Opens every Flash game of miniWEB's catalog in headless Chrome with miniWEB's Ruffle, waits, takes a screenshot
and records the console errors. No AI. Results: ruffle/<id>.json (status: renders, blank, error, skipped) and
ruffle/summary.json; screenshots go to ~/Developer/Projects/miniWEB-shots (local only, not in the repository).
A local server answers for every host (Chrome maps all host names to it), serving the files of the game's zip
the same way miniWEB does. Shockwave games are skipped (DirPlayer is not tested here yet).

Usage: tools/ruffle_check.py [--limit N] [--only id,id] [--wait S] [--again] [--status error,blank]
(cdn.ruffle.rs stays on the network: Ruffle fetches Flex/TLF libraries (.swz) from it, as in the app.)
"""
import argparse, hashlib, http.server, json, os, re, shutil, socketserver, subprocess, sys, tempfile, threading, time
import urllib.parse, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(os.path.dirname(ROOT), "miniWEB")
OUT = os.path.join(ROOT, "ruffle")
SHOTS = os.path.expanduser("~/Developer/Projects/miniWEB-shots")
RUFFLE = os.path.join(APP, "assets", "ruffle")
DIRPLAYER = os.path.join(APP, "assets", "dirplayer")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 8765
DOWNLOAD = "https://download.flashpointarchive.org/gib-roms/Games/"
UA = "miniWEB-db scan (+https://github.com/victoriemini/miniWEB-db)"
TYPES = {".swf": "application/x-shockwave-flash", ".wasm": "application/wasm", ".js": "text/javascript",
         ".html": "text/html", ".htm": "text/html", ".xml": "text/xml", ".json": "application/json",
         ".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".mp3": "audio/mpeg", ".css": "text/css"}
CONFIG = ("<script>window.RufflePlayer=window.RufflePlayer||{};window.RufflePlayer.config={publicPath:'/__ruffle/',"
          "polyfills:true,autoplay:'on',unmuteOverlay:'hidden',splashScreen:false,letterbox:'on',contextMenu:'off',"
          "showSwfDownload:false,warnOnUnsupportedContent:false,openUrlMode:'deny',logLevel:'warn'};</script>"
          "<script src='/__ruffle/ruffle.js'></script>")
PAGE = ("<!DOCTYPE html><html><head><meta charset='utf-8'>" + CONFIG + "<style>html,body{margin:0;background:#000;"
        "height:100%}embed,ruffle-embed{display:block;width:100vw;height:100vh}</style></head><body><embed src='{swf}'></body></html>")

DIR_JS = "<script src='/__dirplayer/dirplayer-polyfill.js' data-disable-flash></script>"
DIR_PAGE = ("<!DOCTYPE html><html><head><meta charset='utf-8'><style>html,body{margin:0;width:100%;height:100%;"
            "background:#000;overflow:hidden}[data-dirplayer-mount]{display:block;width:100vw;height:100vh}"
            "[data-dirplayer-mount]>div{width:100%;height:100%}</style></head><body>"
            "<embed type='application/x-director' src='{dcr}' width='100%' height='100%'>" + DIR_JS + "</body></html>")

game_dir = None
director = False   # the game being tested is Shockwave: pages get DirPlayer instead of Ruffle   # content/ folder of the game being tested


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(u.path)
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        if path.startswith("/__ruffle/"):
            f = os.path.join(RUFFLE, os.path.basename(path))
        elif path.startswith("/__dirplayer/"):
            f = os.path.join(DIRPLAYER, os.path.basename(path))
        elif path.endswith("/__mwdir.html"):
            dcr = urllib.parse.parse_qs(u.query).get("dcr", [""])[0].replace("'", "%27")
            return self.send(200, DIR_PAGE.replace("{dcr}", dcr).encode(), "text/html")
        elif path.endswith("/__mwtest.html"):
            swf = urllib.parse.parse_qs(u.query).get("swf", [""])[0]
            return self.send(200, PAGE.replace("{swf}", swf).encode(), "text/html")
        else:
            if ".." in path:
                return self.send(404, b"", "text/plain")
            f = os.path.join(game_dir or "", host, path.lstrip("/"))
            if os.path.isdir(f):
                f = os.path.join(f, "index.html")
        if not os.path.isfile(f) and not path.startswith("/__"):
            legacy(host, u.path, f)   # like miniWEB: files missing from the zip come from Flashpoint Legacy
        if not os.path.isfile(f):
            return self.send(404, b"", "text/plain")
        b = open(f, "rb").read()
        ext = os.path.splitext(f)[1].lower()
        if ext in (".html", ".htm") and not path.startswith("/__"):
            inj = (DIR_JS if director else CONFIG).encode()
            if director:   # the polyfill goes at the end of the body, after the <embed>/<object>
                b = re.sub(rb"(?i)</body>", inj + b"</body>", b, count=1) if re.search(rb"(?i)</body>", b) else b + inj
            else:
                b = re.sub(rb"(?i)<head[^>]*>", lambda m: m.group(0) + inj, b, count=1) \
                    if re.search(rb"(?i)<head", b) else inj + b
        self.send(200, b, TYPES.get(ext, "application/octet-stream"))

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)


LEGACY = "https://infinity.flashpointarchive.org/Flashpoint/Legacy/htdocs/"
missing = set()


def legacy(host, encoded_path, dest):
    key = host + encoded_path
    if key in missing or not re.fullmatch(r"[a-z0-9.-]+", host):
        return
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    r = subprocess.run(["curl", "-fsSL", "-m", "30", "-A", UA, "-o", dest, LEGACY + host + encoded_path],
                       capture_output=True)
    if r.returncode:
        missing.add(key)
        if os.path.exists(dest):
            os.remove(dest)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def gray32(png):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", png, "-vf", "scale=32:32,format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    return r.stdout


def flatness(png):
    """Standard deviation and mean of a 32x32 grey version of the screenshot (0 = one flat colour)."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", png, "-vf", "scale=32:32,format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    px = r.stdout
    if not px:
        return 0.0, 0.0
    m = sum(px) / len(px)
    return round((sum((p - m) ** 2 for p in px) / len(px)) ** 0.5, 1), round(m, 1)


def test(g, wait, tmp, interact=False):
    global game_dir
    z = os.path.join(tmp, "game.zip")
    url = DOWNLOAD + g["id"] + "-" + str(g["zip"]) + ".zip"
    r = subprocess.run(["curl", "-fsSL", "--retry", "3", "-A", UA, "-o", z, url], capture_output=True, text=True)
    if r.returncode:
        return {"status": "error", "errors": ["download: " + r.stderr.strip()[:200]]}
    ex = os.path.join(tmp, "x")
    shutil.rmtree(ex, ignore_errors=True)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(ex)
    os.remove(z)
    game_dir = os.path.join(ex, "content")
    global director
    director = g.get("platform") == "Shockwave"
    main = g["url"].split(" ")[0].split("?")[0].strip('"')
    if director and re.search(r"\.(dcr|dir|dxr)$", main, re.I):
        target = main.rsplit("/", 1)[0] + "/__mwdir.html?dcr=" + urllib.parse.quote(main, safe="")
    else:
        target = main if not main.lower().endswith(".swf") else \
        main.rsplit("/", 1)[0] + "/__mwtest.html?swf=" + urllib.parse.quote(main, safe="")
    target = target.replace("https://", "http://")
    sp = urllib.parse.urlsplit(main)
    local = os.path.join(game_dir, sp.netloc.lower(), urllib.parse.unquote(sp.path).lstrip("/"))
    if not os.path.isfile(local):
        legacy(sp.netloc.lower(), sp.path, local)
    if not os.path.isfile(local):
        shutil.rmtree(ex, ignore_errors=True)
        return {"status": "error", "errors": ["main file not found: " + main]}
    shot = os.path.join(tmp, "shot.png")
    prof = os.path.join(tmp, "profile")
    logf = os.path.join(tmp, "console.log")
    # a real Chrome window (headless Chrome does not draw Ruffle's WebGL in real time), off screen
    cmd = [CHROME, "--no-first-run", "--no-default-browser-check", "--mute-audio", "--remote-debugging-port=9333",
           "--autoplay-policy=no-user-gesture-required", "--window-position=" + os.environ.get("MW_WINDOW_POS", "-3000,0"),
           "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
           "--disable-background-timer-throttling", "--window-size=960,720",
           "--disable-features=HttpsUpgrades,HttpsFirstBalancedModeAutoEnable,HttpsFirstModeV2ForTypicallySecureUsers",
           f"--host-resolver-rules=MAP * 127.0.0.1:{PORT}, EXCLUDE cdn.ruffle.rs", f"--user-data-dir={prof}", "--new-window", target]
    chrome = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        shot2 = os.path.join(tmp, "shot2.png")
        subprocess.run(["node", os.path.join(ROOT, "tools", "cdp_shot.mjs"), "9333", str(wait), shot, logf]
                       + ([shot2] if interact else []), capture_output=True, timeout=wait + 90)
    except subprocess.TimeoutExpired:
        pass
    finally:
        chrome.terminate()
        try:
            chrome.wait(10)
        except subprocess.TimeoutExpired:
            chrome.kill()
    console = open(logf, encoding="utf-8", errors="replace").read().splitlines() if os.path.isfile(logf) else []
    log = "\n".join(console[-3:])
    shutil.rmtree(ex, ignore_errors=True)
    shutil.rmtree(prof, ignore_errors=True)
    errors = [c[:300] for c in console if re.search(r"error|panic|unsupported|failed|not implemented", c, re.I)]
    res = {"errors": errors[:15], "console": len(console)}
    if not os.path.isfile(shot):
        res["status"] = "error"
        res["errors"].append("no screenshot: " + " | ".join(l[-160:] for l in log.strip().splitlines()[-3:]))
        return res
    sd, mean = flatness(shot)
    res["flatness"] = sd
    res["brightness"] = mean
    res["status"] = "error" if any(re.search(r"panicked|has encountered a major issue|RuntimeError: unreachable", e, re.I) for e in errors) else \
        ("blank" if sd < 4 else "renders")
    os.makedirs(SHOTS, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", shot, "-vf", "scale=480:-1", "-q:v", "5",
                    os.path.join(SHOTS, g["id"] + ".jpg")])
    if interact and os.path.isfile(shot2):
        a, b = gray32(shot), gray32(shot2)
        if a and b and len(a) == len(b):
            res["afterInput"] = {"changed": round(sum(abs(x - y) for x, y in zip(a, b)) / len(a), 1)}
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", shot2, "-vf", "scale=480:-1", "-q:v", "5",
                        os.path.join(SHOTS, g["id"] + "_input.jpg")])
        os.remove(shot2)
    elif interact:
        res["afterInput"] = {"changed": None}
    os.remove(shot)
    return res


def summary():
    recs = [json.load(open(os.path.join(OUT, n))) for n in sorted(os.listdir(OUT))
            if n.endswith(".json") and n != "summary.json"]
    st = {}
    for r in recs:
        st.setdefault(r["status"], []).append(r["id"])
    s = {"games": len(recs), "byStatus": {k: len(v) for k, v in st.items()},
         "blank": st.get("blank", []), "error": st.get("error", [])}
    ai = [r for r in recs if r.get("afterInput", {}).get("changed") is not None]
    if ai:   # changed: mean grey difference (0-255) of the screenshots before and after the input
        s["afterInput"] = {"tested": len(ai), "reacts": sum(r["afterInput"]["changed"] >= 3 for r in ai),
                           "noReaction": [r["id"] for r in ai if r["afterInput"]["changed"] < 3]}
    json.dump(s, open(os.path.join(OUT, "summary.json"), "w"), indent=1)
    print("summary:", s["byStatus"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only")
    ap.add_argument("--wait", type=float, default=25)
    ap.add_argument("--again", action="store_true")
    ap.add_argument("--shockwave", action="store_true", help="test the Shockwave games with miniWEB's DirPlayer")
    ap.add_argument("--interact", action="store_true",
                    help="games that render: click, Enter, Space, then a second screenshot (afterInput.changed)")
    ap.add_argument("--status", help="test again the games with these results, e.g. error,blank")
    a = ap.parse_args()
    games = json.load(open(os.path.join(APP, "assets", "flashpoint", "catalog.json")))["games"]
    if a.only:
        games = [g for g in games if g["id"] in set(a.only.split(","))]
    os.makedirs(OUT, exist_ok=True)
    srv = Server(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tmp = tempfile.mkdtemp(prefix="mwruffle-")
    ver = open(os.path.join(RUFFLE, "VERSAO.txt")).read().strip()
    done = 0
    for g in games:
        out = os.path.join(OUT, g["id"] + ".json")
        if a.shockwave:
            old = json.load(open(out)) if os.path.exists(out) else {}
            if g.get("platform") != "Shockwave" or (old.get("status") not in (None, "skipped") and not a.again):
                continue
        elif a.interact:
            old = json.load(open(out)) if os.path.exists(out) else {}
            if old.get("status") != "renders" or ("afterInput" in old and not a.again):
                continue
        elif os.path.exists(out) and not a.again:
            if not a.status or json.load(open(out)).get("status") not in a.status.split(","):
                continue
        if a.limit and done >= a.limit:
            break
        rec = {"id": g["id"], "title": g["title"], "ruffle": ver, "tested": time.strftime("%Y-%m-%d")}
        if g.get("platform") == "Shockwave" and not a.shockwave:
            rec["status"] = "skipped"
        else:
            if g.get("platform") == "Shockwave":
                rec["player"] = "dirplayer " + open(os.path.join(DIRPLAYER, "VERSION.txt")).read().strip()
            try:
                rec.update(test(g, a.wait, tmp, a.interact))
            except Exception as e:
                rec.update(status="error", errors=[repr(e)[:200]])
        json.dump(rec, open(out, "w"), ensure_ascii=False, indent=1)
        done += 1
        print(f"{done} {g['id']} {g['title']}: {rec['status']}", flush=True)
    shutil.rmtree(tmp, ignore_errors=True)
    srv.shutdown()
    summary()


if __name__ == "__main__":
    main()
