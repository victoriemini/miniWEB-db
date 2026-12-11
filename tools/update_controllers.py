"""Updates controllers/controllers.json from the open controller databases.

Usage:
  python3 -I tools/update_controllers.py

Sources (downloaded, parsed as text, never run):
  - libretro/retroarch-joypad-autoconfig (MIT), folder android/: RetroArch's Android profiles, with the name of each
    controller and its USB vendor and product ids.
  - mdqinc/SDL_GameControllerDB (zlib), gamecontrollerdb.txt: SDL mappings. Linux, Windows and macOS GUIDs carry the
    USB vendor and product ids (Android GUIDs are hashes and are skipped).

Output: one entry per "vvvv:pppp" (hex vendor:product) with the controller's name, its button layout family
(xbox, playstation, nintendo, or "" when unknown) and the source. RetroArch profiles win over SDL.
The family comes from the vendor (Microsoft, Sony, Nintendo), a "Cross" label on the bottom button, or the name
("Xbox", "DualSense", "Switch"...). RetroArch's other button labels are not used: many profiles name the RetroPad
buttons, not the printed ones.
The upstream licenses are copied next to the output.
"""
import io
import json
import os
import re
import tarfile
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "controllers")
AUTOCONFIG = "libretro/retroarch-joypad-autoconfig"
SDLDB = "mdqinc/SDL_GameControllerDB"

VENDORS = {0x045E: "xbox", 0x054C: "playstation", 0x057E: "nintendo"}
NAMES = [
    ("playstation", re.compile(r"\b(PS[2-5]|PS ?Vita|Dual ?Shock|Dual ?Sense|PlayStation|Sony)", re.I)),
    ("xbox", re.compile(r"\b(X-?Box|XInput)", re.I)),
    ("nintendo", re.compile(r"\b(Switch|Joy-?Cons?|Nintendo|Wii ?U?|GameCube|SNES|N64|NSO)\b", re.I)),
]


def get(url):
    # curl instead of urllib: it uses the system certificates (python.org builds on macOS have none)
    return subprocess.run(["curl", "-fsSL", "-m", "120", "-A", "miniWEB-db", url], check=True, capture_output=True).stdout


def head(repo):
    return json.loads(get(f"https://api.github.com/repos/{repo}/commits/master"))["sha"]


def family(vendor, name, south_label=""):
    if vendor in VENDORS:
        return VENDORS[vendor]
    if "cross" in south_label.lower():
        return "playstation"
    for fam, rx in NAMES:
        if rx.search(name):
            return fam
    return ""


def autoconfig(sha):
    data = get(f"https://codeload.github.com/{AUTOCONFIG}/tar.gz/{sha}")
    out, lic = {}, ""
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        for m in t.getmembers():
            if not m.isfile():
                continue
            parts = m.name.split("/")
            if len(parts) == 2 and parts[1] == "COPYING":
                lic = t.extractfile(m).read().decode("utf-8")
            if len(parts) != 3 or parts[1] != "android" or not parts[2].endswith(".cfg"):
                continue
            kv = dict(re.findall(r'^\s*(\w+)\s*=\s*"([^"]*)"', t.extractfile(m).read().decode("utf-8", "replace"), re.M))
            try:
                v, p = int(kv["input_vendor_id"]), int(kv["input_product_id"])
            except (KeyError, ValueError):
                continue
            if not (0 < v < 0x10000 and 0 <= p < 0x10000):
                continue
            name = (kv.get("input_device_display_name") or kv.get("input_device") or "").strip()
            key = f"{v:04x}:{p:04x}"
            if name and key not in out:
                out[key] = {"name": name, "family": family(v, name, kv.get("input_b_btn_label", "")), "source": "retroarch"}
    return out, lic


def sdl(sha):
    text = get(f"https://raw.githubusercontent.com/{SDLDB}/{sha}/gamecontrollerdb.txt").decode("utf-8", "replace")
    out = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split(",")
        guid, name = f[0].lower(), f[1].strip() if len(f) > 1 else ""
        plat = re.search(r"platform:([^,]*)", line)
        if not name or not plat or plat.group(1) not in ("Linux", "Windows", "Mac OS X"):
            continue
        # SDL 2 GUID with ids: bus (2 bytes LE) + crc (2) + vendor (2 LE) + 0000 + product (2 LE) + 0000 + version + ...
        if not re.fullmatch(r"[0-9a-f]{4}[0-9a-f]{4}[0-9a-f]{4}0000[0-9a-f]{4}0000[0-9a-f]{8}", guid):
            continue
        v = int(guid[10:12] + guid[8:10], 16)
        p = int(guid[18:20] + guid[16:18], 16)
        if v == 0:
            continue
        key = f"{v:04x}:{p:04x}"
        if key not in out:
            out[key] = {"name": name, "family": family(v, name), "source": "sdl"}
    lic = get(f"https://raw.githubusercontent.com/{SDLDB}/{sha}/LICENSE").decode("utf-8")
    return out, lic


def main():
    a_sha, s_sha = head(AUTOCONFIG), head(SDLDB)
    ra, ra_lic = autoconfig(a_sha)
    sd, sd_lic = sdl(s_sha)
    merged = dict(sd)
    merged.update(ra)
    os.makedirs(OUT, exist_ok=True)
    rows = [f"  {json.dumps(k)}: {json.dumps(merged[k], ensure_ascii=False)}" for k in sorted(merged)]
    with open(os.path.join(OUT, "controllers.json"), "w", encoding="utf-8") as f:   # one controller per line: small diffs
        f.write('{"sources": ' + json.dumps({AUTOCONFIG: a_sha, SDLDB: s_sha}) + ',\n"controllers": {\n')
        f.write(",\n".join(rows) + "\n}}\n")
    with open(os.path.join(OUT, "LICENSE-retroarch-joypad-autoconfig"), "w", encoding="utf-8") as f:
        f.write(ra_lic)
    with open(os.path.join(OUT, "LICENSE-SDL_GameControllerDB"), "w", encoding="utf-8") as f:
        f.write(sd_lic)
    fams = {}
    for e in merged.values():
        fams[e["family"] or "?"] = fams.get(e["family"] or "?", 0) + 1
    print(f"controllers.json: {len(merged)} controllers ({len(ra)} RetroArch, {len(sd)} SDL), families {fams}")


if __name__ == "__main__":
    main()
