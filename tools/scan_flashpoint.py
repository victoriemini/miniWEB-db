#!/usr/bin/env python3
"""Scans the Flashpoint games of miniWEB's catalog, one at a time, without AI: downloads the zip, records every game
file (name, size, sha256) and what the SWFs show (stage, ActionScript version, packages, loader classes, keyboard
and mouse use), then deletes the zip. Results: scan/<id>.json (one per game) and scan/summary.json (files shared
between games, like loading screens, and totals). Stops and resumes anywhere: a game with a result is skipped.

Usage:
  tools/scan_flashpoint.py [--limit N] [--only id,id] [--pause S] [--retry-errors]
  tools/scan_flashpoint.py --summary
Paths default to the sibling checkout ../miniWEB (catalog and tools/flash/swf.py).
"""
import argparse, hashlib, json, lzma, os, re, struct, subprocess, sys, tempfile, time, zipfile, zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(os.path.dirname(ROOT), "miniWEB")
OUT = os.path.join(ROOT, "scan")
DOWNLOAD = "https://download.flashpointarchive.org/gib-roms/Games/"
UA = "miniWEB-db scan (+https://github.com/victoriemini/miniWEB-db)"
GAME_EXT = (".swf", ".dcr", ".dir", ".dxr", ".cct", ".cst", ".cxt", ".x32", ".html", ".htm", ".js", ".xml")
KEY_WORDS = {"keyCode", "charCode", "KeyboardEvent", "KEY_DOWN", "KEY_UP", "isDown", "getCode", "Key",
             "LEFT", "RIGHT", "UP", "DOWN", "SPACE", "ENTER", "SHIFT", "CONTROL", "ESCAPE", "TAB"}
MOUSE_WORDS = {"MouseEvent", "CLICK", "MOUSE_DOWN", "MOUSE_UP", "MOUSE_MOVE", "onPress", "onRelease", "_xmouse",
               "mouseX", "onMouseDown", "onMouseMove"}
LOADER_RE = re.compile(r"pre-?load|loader|loading|splash|intro|CNGraphic|bootscreen", re.I)
FAMILIES = [("cn-graphic-loader", re.compile(r"PreloadCNGraphicLoader")),
            ("cn-loader-screen-art", re.compile(r"GraphicLoaderCNScreen")),
            ("uss-preloader", re.compile(r"com\.ussgames\.preLoader")),
            ("cn-achievements", re.compile(r"com\.cartoonnetwork\.AchievementSystem"))]

sys.path.insert(0, os.path.join(APP, "tools", "flash"))
import swf  # noqa: E402  (miniWEB's SWF/ABC reader)


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def swf_bytes(d):
    if d[:3] == b"CWS":
        return d[:8] + zlib.decompress(d[8:])
    if d[:3] == b"ZWS":   # LZMA: 4-byte compressed size, 5 props bytes, raw LZMA1 data
        props = d[12:17]
        dict_size = struct.unpack_from("<I", props, 1)[0]
        filt = [{"id": lzma.FILTER_LZMA1, "dict_size": dict_size, "lc": props[0] % 9,
                 "lp": (props[0] // 9) % 5, "pb": props[0] // 45}]
        body = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=filt).decompress(d[17:])
        return b"FWS" + d[3:8] + body
    return d


def as2_strings(body, out):
    """Constant pool strings of an AS2 DoAction body."""
    o = 0
    while o < len(body):
        code = body[o]; o += 1
        if code == 0:
            break
        if code < 0x80:
            continue
        ln = struct.unpack_from("<H", body, o)[0]; o += 2
        if code == 0x88:
            n = struct.unpack_from("<H", body, o)[0]; p = o + 2
            for _ in range(n):
                e = body.find(b"\0", p)
                if e < 0:
                    break
                out.add(body[p:e].decode("latin-1")); p = e + 1
        o += ln


def walk_tags(d, o, end, acc):
    for code, body in swf.tags(d, o, end):
        acc["tags"].add(code)
        if code in (12, 59):   # DoAction, DoInitAction
            as2_strings(body[2:] if code == 59 else body, acc["as2"])
        elif code == 39:       # DefineSprite: nested tags
            sub = bytes(body)
            walk_tags(sub, 4, len(sub), acc)
        elif code == 43:
            acc["labels"].add(swf.cstr(body, 0)[0])
        elif code == 76:
            n = struct.unpack_from("<H", body)[0]; q = 2
            for _ in range(n):
                q += 2; nm, q = swf.cstr(body, q); acc["symbols"].add(nm)


def scan_swf(raw):
    d = swf_bytes(raw)
    hd, o = swf.header(d)
    acc = {"tags": set(), "as2": set(), "labels": set(), "symbols": set()}
    walk_tags(d, o, len(d), acc)
    classes, words = [], set(acc["as2"])
    for _, a in swf.abcs(d):
        words.update(a.strs)
        classes += [n for _, n, _ in swf.classes(a)]
    names = set(classes) | acc["symbols"]
    pk = {}
    for c in classes:
        p = c.rsplit(".", 1)[0] if "." in c else ""
        if p:
            top = ".".join(p.split(".")[:3])
            pk[top] = pk.get(top, 0) + 1
    as3 = 82 in acc["tags"] or 72 in acc["tags"]
    text = " ".join(sorted(names))
    return {
        "version": hd["version"], "width": hd["width"], "height": hd["height"], "fps": round(hd["fps"], 2),
        "frames": hd["frames"], "as": 3 if as3 else (2 if acc["as2"] else 1),
        "classes": len(classes),
        "packages": sorted(pk, key=lambda k: -pk[k])[:12],
        "loaders": sorted(n for n in names if LOADER_RE.search(n))[:20],
        "families": [f for f, r in FAMILIES if r.search(text)],
        "keys": sorted(KEY_WORDS & words),
        "mouse": sorted(MOUSE_WORDS & words),
        "labels": sorted(l for l in acc["labels"] if LOADER_RE.search(l))[:10],
    }


def scan_zip(path, game):
    main = game["url"].split("://", 1)[-1].split("?")[0].lower()
    files = []
    with zipfile.ZipFile(path) as z:
        for e in z.infolist():
            n = e.filename
            if e.is_dir() or not n.startswith("content/") or not n.lower().endswith(GAME_EXT):
                continue
            b = z.read(e)
            rel = n[len("content/"):]
            f = {"path": rel, "size": len(b), "sha256": sha256(b)}
            if rel.lower() == main:
                f["main"] = True
            if rel.lower().endswith(".swf"):
                try:
                    f["swf"] = scan_swf(b)
                except Exception as ex:   # broken or unusual SWF: keep the hash
                    f["swf_error"] = repr(ex)[:200]
            files.append(f)
    return files


def download(game, dest):
    url = DOWNLOAD + game["id"] + "-" + str(game["zip"]) + ".zip"
    # curl: python.org's Python has no CA certificates on this Mac
    r = subprocess.run(["curl", "-fsSL", "--retry", "3", "-A", UA, "-o", dest, url], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("download: " + r.stderr.strip()[:200])
    h = hashlib.sha256()
    with open(dest, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if game.get("sha256") and h.hexdigest() != game["sha256"]:
        raise RuntimeError("zip sha256 differs from the catalog")


def run(args):
    games = json.load(open(os.path.join(APP, "assets", "flashpoint", "catalog.json")))["games"]
    if args.only:
        keep = set(args.only.split(","))
        games = [g for g in games if g["id"] in keep]
    os.makedirs(OUT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="mwscan-")
    done = 0
    for g in games:
        out = os.path.join(OUT, g["id"] + ".json")
        if os.path.exists(out):
            if not args.retry_errors or "error" not in json.load(open(out)):
                continue
        if args.limit and done >= args.limit:
            break
        rec = {"id": g["id"], "title": g["title"], "platform": g.get("platform") or "Flash", "url": g["url"],
               "scanned": time.strftime("%Y-%m-%d")}
        z = os.path.join(tmp, "game.zip")
        try:
            download(g, z)
            rec["files"] = scan_zip(z, g)
        except Exception as ex:
            rec["error"] = repr(ex)[:300]
        finally:
            if os.path.exists(z):
                os.remove(z)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=1)
            f.write("\n")
        done += 1
        print(f"{done} {g['id']} {g['title']}: " + ("ERROR " + rec["error"] if "error" in rec else
                                                     f"{len(rec['files'])} files"), flush=True)
        time.sleep(args.pause)
    os.rmdir(tmp)
    summary()


def summary():
    recs = [json.load(open(os.path.join(OUT, n))) for n in sorted(os.listdir(OUT))
            if n.endswith(".json") and n != "summary.json"]
    by_hash, fam, plat, as_v, errors = {}, {}, {}, {}, []
    for r in recs:
        plat[r["platform"]] = plat.get(r["platform"], 0) + 1
        if "error" in r:
            errors.append(r["id"]); continue
        for f in r["files"]:
            e = by_hash.setdefault(f["sha256"], {"names": set(), "size": f["size"], "games": set()})
            e["names"].add(f["path"].rsplit("/", 1)[-1]); e["games"].add(r["id"])
            s = f.get("swf")
            if s and f.get("main"):
                as_v[str(s["as"])] = as_v.get(str(s["as"]), 0) + 1
            for x in (s or {}).get("families", []):
                fam.setdefault(x, set()).add(r["id"])
    shared = sorted(([{"sha256": h, "names": sorted(e["names"]), "size": e["size"], "games": sorted(e["games"])}
                      for h, e in by_hash.items() if len(e["games"]) > 1]), key=lambda x: -len(x["games"]))
    loaders = {}
    for r in recs:
        for f in r.get("files", []):
            n = f["path"].rsplit("/", 1)[-1]
            if f.get("main") or not n.lower().endswith((".swf", ".dcr")) or not LOADER_RE.search(n):
                continue
            e = loaders.setdefault(f["sha256"], {"names": set(), "size": f["size"], "games": set()})
            e["names"].add(n); e["games"].add(r["id"])
    loader_files = sorted(({"sha256": h, "names": sorted(e["names"]), "size": e["size"], "games": sorted(e["games"])}
                           for h, e in loaders.items()), key=lambda x: (-len(x["games"]), x["names"]))
    s = {"games": len(recs), "errors": errors, "platforms": plat, "mainSwfActionScript": as_v,
         "loaderFamilies": {k: sorted(v) for k, v in fam.items()}, "loaderFiles": loader_files,
         "sharedFiles": shared}
    with open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"summary: {len(recs)} games, {len(errors)} errors, {len(shared)} files shared by 2+ games")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only")
    ap.add_argument("--pause", type=float, default=3)
    ap.add_argument("--retry-errors", action="store_true")
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args()
    summary() if a.summary else run(a)
