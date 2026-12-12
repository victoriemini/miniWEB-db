#!/usr/bin/env python3
"""Local vision model (Ollama) over the screenshots of tools/ruffle_check.py (~/Developer/Projects/miniWEB-shots):
which screen the game reached, whether its logo shows, the text on screen. Results: ai/screens/<id>.json
(review: local-ai). Resumes anywhere. Usage: tools/ai_vision.py [--limit N] [--model gemma3:4b]  (qwen2.5vl does not load in Ollama 0.40)
"""
import argparse, base64, glob, json, os, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.expanduser("~/Developer/Projects/miniWEB-shots")
PROMPT = ("This is a screenshot of a Flash or Shockwave web game, taken 25 seconds after it started. Answer JSON: "
          "{\"screen\": one of \"title\", \"menu\", \"instructions\", \"loading\", \"gameplay\", \"intro\", "
          "\"error\", \"blank\", \"other\"; \"logo_visible\": true or false (the game's title logo); "
          "\"text\": the readable text on screen, short; \"genre\": a guess like platformer, puzzle, sports, racing, "
          "coloring, quiz, dress-up, shooter, or unknown}.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--model", default="gemma3:4b")
    a = ap.parse_args()
    out_dir = os.path.join(ROOT, "ai", "screens")
    os.makedirs(out_dir, exist_ok=True)
    titles = {}
    for p in glob.glob(os.path.join(ROOT, "ruffle", "*.json")):
        r = json.load(open(p))
        if "id" in r:
            titles[r["id"]] = r.get("title", "")
    done = 0
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for shot in sorted(glob.glob(os.path.join(SHOTS, "*.jpg"))):
        gid = os.path.basename(shot)[:-4]
        if "_" in gid:
            continue   # second screenshots of --interact
        out = os.path.join(out_dir, gid + ".json")
        if os.path.exists(out):
            continue
        if a.limit and done >= a.limit:
            break
        t = time.time()
        rec = {"id": gid, "title": titles.get(gid, ""), "model": a.model, "review": "local-ai",
               "date": time.strftime("%Y-%m-%d")}
        body = json.dumps({"model": a.model, "prompt": PROMPT, "stream": False, "format": "json",
                           "images": [base64.b64encode(open(shot, "rb").read()).decode()],
                           "options": {"temperature": 0.1}}).encode()
        try:
            req = urllib.request.Request("http://127.0.0.1:11434/api/generate", body,
                                         {"Content-Type": "application/json"})
            with opener.open(req, timeout=600) as r:
                rec.update(json.loads(json.loads(r.read())["response"]))
        except Exception as e:
            rec["error"] = repr(e)[:300]
        json.dump(rec, open(out, "w"), ensure_ascii=False, indent=1)
        done += 1
        print(f"{done} {rec['title'][:40]}: {rec.get('screen', 'ERROR')} ({time.time() - t:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
