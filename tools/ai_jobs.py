#!/usr/bin/env python3
"""Local-AI jobs over miniWEB's Flashpoint catalog (Ollama on this Mac; no paid API). Results are drafts for review.

  describe-pt  Brazilian Portuguese translation of each game's catalog description -> ai/describe-pt/<id>.json
  controls     EXPERIMENTAL (poor results with a 7B model: instructions are usually static text, drawn as glyphs,
               which this script cannot read). Downloads each Flash game, pulls the readable texts about keys and mouse out of its SWFs (no AI),
               then asks the model for a key -> action list, using also the key codes of scan/<id>.json
               -> ai/controls/<id>.json
Resumes anywhere (a game with a result is skipped). Usage: tools/ai_jobs.py <job> [--limit N] [--only id,id]
[--model qwen2.5:7b]
"""
import argparse, json, os, re, sys, tempfile, time, urllib.request, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import scan_flashpoint as sf  # noqa: E402  (download, SWF decompression)

OLLAMA = "http://127.0.0.1:11434/api/generate"
HINT = re.compile(r"arrow|key|space ?bar|spacebar|mouse|click|press|jump|shoot|move|control|instruction|W ?A ?S ?D|"
                  r"enter|shift|ctrl|pause|aim|fire|drag", re.I)
NOISE = re.compile(r"^[\w.$:/<>-]+$|function|\.as\b|flash\.|adobe|http|\{|\}|=|;")


def ask(model, prompt):
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "format": "json",
                       "options": {"temperature": 0.1, "num_ctx": 8192}}).encode()
    req = urllib.request.Request(OLLAMA, body, {"Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=600) as r:
        return json.loads(json.loads(r.read())["response"])


def texts_from_zip(path):
    found = []
    with zipfile.ZipFile(path) as z:
        for e in z.infolist():
            if not e.filename.lower().endswith(".swf"):
                continue
            try:
                d = sf.swf_bytes(z.read(e))
            except Exception:
                continue
            for m in re.findall(rb"[\x20-\x7e]{10,300}", d):
                t = m.decode("latin-1").strip()
                if HINT.search(t) and not NOISE.search(t) and " " in t and t not in found:
                    found.append(t)
    return found[:60]


def job_describe(g, model):
    desc = (g.get("description") or "").strip()
    if not desc:
        return {"skipped": "no description"}
    r = ask(model, "Translate this video game description into Brazilian Portuguese. Keep names of games, "
                   "characters and shows as they are. Answer JSON {\"pt\": \"...\"}.\n\n" + desc[:3000])
    return {"review": "local-ai", "pt": r.get("pt", "")}


def job_controls(g, model, tmp):
    scan = os.path.join(ROOT, "scan", g["id"] + ".json")
    keys = []
    if os.path.exists(scan):
        for f in json.load(open(scan)).get("files", []):
            keys += [k for k in f.get("swf", {}).get("keycodes", []) if k not in keys]
    z = os.path.join(tmp, "g.zip")
    sf.download(g, z)
    texts = texts_from_zip(z)
    os.remove(z)
    if not texts and not keys:
        return {"texts": 0, "keys": [], "controls": [], "note": "no key texts or key codes found"}
    prompt = ("You document the controls of a Flash game. Game: " + g["title"] + ".\n"
              "Key codes the game code tests (may include unused or cheat keys): " + (", ".join(keys) or "none") + "\n"
              "Texts found inside the game files (some are instructions shown to the player):\n- "
              + "\n- ".join(texts) + "\n\n"
              "Using only this evidence, answer JSON {\"controls\": [{\"keys\": [KEY, ...], \"action\": ACTION, "
              "\"evidence\": THE TEXT ABOVE THAT SHOWS IT}], \"mouse\": \"what the mouse does, or empty\", "
              "\"confidence\": \"low|medium|high\"}. KEY is one of: Left, Right, Up, Down, Space, Enter, Shift, Ctrl, "
              "Escape, Mouse, or a letter or digit. Every control needs a text above as evidence; a key code alone is "
              "not enough to know its action. If the texts do not say what the keys do, answer an empty controls list "
              "and confidence low.")
    r = ask(model, prompt)
    ctl = [c for c in r.get("controls", []) if isinstance(c, dict) and c.get("evidence")
           and any(c["evidence"][:40].lower() in t.lower() or t.lower()[:40] in c["evidence"].lower() for t in texts)]
    return {"review": "local-ai", "texts": len(texts), "keys": keys, "evidence": texts[:20], "controls": ctl,
            "mouse": r.get("mouse", ""), "confidence": r.get("confidence", "low")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("job", choices=["describe-pt", "controls"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only")
    ap.add_argument("--model", default="qwen2.5:7b")
    a = ap.parse_args()
    games = json.load(open(os.path.join(sf.APP, "assets", "flashpoint", "catalog.json")))["games"]
    if a.only:
        games = [g for g in games if g["id"] in set(a.only.split(","))]
    out_dir = os.path.join(ROOT, "ai", a.job)
    os.makedirs(out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="mwai-")
    done = 0
    for g in games:
        out = os.path.join(out_dir, g["id"] + ".json")
        if os.path.exists(out) or (a.job == "controls" and g.get("platform") == "Shockwave"):
            continue
        if a.limit and done >= a.limit:
            break
        t = time.time()
        rec = {"id": g["id"], "title": g["title"], "model": a.model, "date": time.strftime("%Y-%m-%d")}
        try:
            rec.update(job_describe(g, a.model) if a.job == "describe-pt" else job_controls(g, a.model, tmp))
        except Exception as e:
            rec["error"] = repr(e)[:300]
        json.dump(rec, open(out, "w"), ensure_ascii=False, indent=1)
        done += 1
        print(f"{done} {g['title']}: {'ERROR' if 'error' in rec else 'ok'} ({time.time() - t:.0f}s)", flush=True)
    os.rmdir(tmp)


if __name__ == "__main__":
    main()
