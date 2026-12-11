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
KEY_NAMES = {8: "Backspace", 9: "Tab", 13: "Enter", 16: "Shift", 17: "Ctrl", 18: "Alt", 27: "Escape", 32: "Space",
             33: "PageUp", 34: "PageDown", 35: "End", 36: "Home", 37: "Left", 38: "Up", 39: "Right", 40: "Down",
             46: "Delete", **{c: chr(c) for c in range(48, 58)}, **{c: chr(c) for c in range(65, 91)},
             **{111 + i: "F%d" % i for i in range(1, 13)}, 186: ";", 187: "=", 188: ",", 189: "-", 190: ".",
             191: "/", 219: "[", 221: "]"}
KEYBOARD_CONST = {"LEFT": 37, "RIGHT": 39, "UP": 38, "DOWN": 40, "SPACE": 32, "ENTER": 13, "SHIFT": 16,
                  "CONTROL": 17, "ESCAPE": 27, "BACKSPACE": 8, "TAB": 9}
URL_RE = re.compile(rb"https?://[\x21-\x7e]{4,160}")
URL_SKIP = re.compile(r"adobe\.com|macromedia\.com|w3\.org|ns\.adobe|purl\.org", re.I)
LOADER_RE = re.compile(r"pre-?load|loader|loading|splash|intro|CNGraphic|bootscreen", re.I)
FAMILIES = [("cn-graphic-loader", re.compile(r"PreloadCNGraphicLoader")),
            ("cn-loader-screen-art", re.compile(r"GraphicLoaderCNScreen")),
            ("uss-preloader", re.compile(r"com\.ussgames\.preLoader")),
            ("cn-achievements", re.compile(r"com\.cartoonnetwork\.AchievementSystem"))]

VERSION = 2   # results of an older version are scanned again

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


def as2_push(body, o, ln, pool):
    """Values of an ActionPush record: ints and pool strings."""
    vals, p, end = [], o, o + ln
    while p < end:
        t = body[p]; p += 1
        if t == 0:
            e = body.find(b"\0", p); vals.append(body[p:e].decode("latin-1")); p = e + 1
        elif t == 1: p += 4
        elif t in (2, 3): pass
        elif t == 4: p += 1
        elif t == 5: p += 1
        elif t == 6:
            v = struct.unpack_from("<d", body[p+4:p+8] + body[p:p+4])[0]; p += 8
            vals.append(int(v) if v == int(v) else v)
        elif t == 7: vals.append(struct.unpack_from("<i", body, p)[0]); p += 4
        elif t == 8: i = body[p]; p += 1; vals.append(pool[i] if i < len(pool) else "")
        elif t == 9: i = struct.unpack_from("<H", body, p)[0]; p += 2; vals.append(pool[i] if i < len(pool) else "")
        else: break
    return vals


def as2_strings(body, out, keys=None):
    """Constant pool strings of an AS2 DoAction body; with keys, the key codes it tests (Key.isDown(n),
    Key.getCode() == n)."""
    o, pool, after_code = 0, [], False
    while o < len(body):
        code = body[o]; o += 1
        if code == 0:
            break
        if code < 0x80:
            continue
        ln = struct.unpack_from("<H", body, o)[0]; o += 2
        if code == 0x88:
            n = struct.unpack_from("<H", body, o)[0]; p = o + 2; pool = []
            for _ in range(n):
                e = body.find(b"\0", p)
                if e < 0:
                    break
                pool.append(body[p:e].decode("latin-1")); p = e + 1
            out.update(pool)
        elif code == 0x96 and keys is not None:
            try:
                vals = as2_push(body, o, ln, pool)
            except Exception:
                vals = []
            ints = [v for v in vals if isinstance(v, int) and v in KEY_NAMES]
            if "isDown" in vals or "Key" in vals or after_code:
                keys.update(ints)
            after_code = "getCode" in vals
        o += ln


def walk_tags(d, o, end, acc):
    for code, body in swf.tags(d, o, end):
        acc["tags"].add(code)
        if code in (12, 59):   # DoAction, DoInitAction
            as2_strings(body[2:] if code == 59 else body, acc["as2"], acc["keycodes"])
        elif code in (20, 36):  # DefineBitsLossless(2): id, format, width, height
            acc["bitmaps"].append(struct.unpack_from("<HH", body, 3))
        elif code in (6, 21, 35, 90):  # JPEG: size from the SOF marker
            m = re.search(rb"\xff[\xc0\xc2]..\x08", body[:65536])
            acc["bitmaps"].append(struct.unpack_from(">HH", body, m.start() + 5)[::-1] if m else (0, 0))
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
    acc = {"tags": set(), "as2": set(), "labels": set(), "symbols": set(), "keycodes": set(), "bitmaps": []}
    walk_tags(d, o, len(d), acc)
    classes, words, keycodes = [], set(acc["as2"]), set(acc["keycodes"])
    for _, a in swf.abcs(d):
        words.update(a.strs)
        classes += [n for _, n, _ in swf.classes(a)]
        keycodes |= as3_keys(a)
    urls = sorted({u.decode("latin-1").rstrip(".,;)'\"") for u in URL_RE.findall(d)} - {""})
    urls = [u for u in urls if not URL_SKIP.search(u)][:20]
    bm = acc["bitmaps"]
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
        "keycodes": [KEY_NAMES[k] for k in sorted(keycodes)],
        "saves": "SharedObject" in words and "getLocal" in words,
        "urls": urls,
        "bitmaps": {"count": len(bm), "big": sum(1 for w, h in bm if w * h >= 256 * 256),
                    "maxSide": max((max(w, h) for w, h in bm), default=0),
                    "pixels": sum(w * h for w, h in bm)},
    }


KEY_CONST_RE = re.compile(r"\b(?:KEY|KEYCODE|K|KC)_([A-Z0-9]+)\b")


def key_by_name(nm, plain):
    """Key code of a constant name: Keyboard.LEFT (plain), Global.KEY_SPACE, K_Z..."""
    m = KEY_CONST_RE.fullmatch(nm)
    base = m.group(1) if m else (nm if plain else "")
    if base in KEYBOARD_CONST:
        return KEYBOARD_CONST[base]
    if len(base) == 1 and base.isalnum():
        return ord(base)
    if m and base in ("CTRL",):
        return 17
    return 0


def as3_keys(a):
    """Key codes an AS3 ABC compares with keyCode (pushes right after reading keyCode, Keyboard.X constants)."""
    found = set()
    for m in a.bodies.values():
        try:
            lines = swf.dis(a, m["code"])
        except Exception:
            continue
        if not any("keyCode" in l or "isDown" in l or KEY_CONST_RE.search(l) for l in lines):
            continue
        window, prev = 0, ""
        for l in lines:
            parts = l.split()
            op = parts[1] if len(parts) > 1 else ""
            if "keyCode" in l or "isDown" in l:
                window = 6
            if op.startswith("getlex") or op.startswith("getproperty"):
                nm = parts[-1] if len(parts) > 2 else ""
                k = key_by_name(nm, prev == "Keyboard" or window > 0)
                if k:
                    found.add(k)
                prev = nm if op.startswith("getlex") else ""
            else:
                prev = ""
            if window and op in ("pushbyte", "pushshort", "pushint", "pushuint"):
                try:
                    v = int(parts[2])
                    if v in KEY_NAMES and v >= 8:
                        found.add(v)
                except (ValueError, IndexError):
                    pass
            if window:
                window -= 1
    return found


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
            old = json.load(open(out))
            if old.get("v", 1) >= VERSION and not (args.retry_errors and "error" in old):
                continue
        if args.limit and done >= args.limit:
            break
        rec = {"id": g["id"], "title": g["title"], "platform": g.get("platform") or "Flash", "url": g["url"],
               "scanned": time.strftime("%Y-%m-%d"), "v": VERSION}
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
