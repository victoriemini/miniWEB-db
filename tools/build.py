"""Checks games/*.json against schema/game.schema.json and compiles them into dist/miniweb-db.sqlite.

Usage:
  python3 -I tools/build.py [--check]

--check only validates (no output file). Standard library only: the validator handles the subset of JSON Schema
the schema uses (type, enum, pattern, required, properties, additionalProperties: false, items).

The SQLite file is what miniWEB reads. Tables:
  meta(key, value)                     version (UTC date and time of the build), schema, games
  games(id, title, entry)              entry = the whole JSON
  unavailable(id, since, reason)       zips missing from the Flashpoint download server
  franchises(id, name)                 franchise corrections (replace Flashpoint's copyright tags)
  controls(id, status)                 controls status, for task lists
  remasters(id, pack, since)           games with a remaster pack
  modules(id, name, category, entry)   shared patch modules (modules/*.json)
  module_variants(module, file, sha256, game)
  controllers(id, name, family, source) id "vvvv:pppp" (USB vendor:product, hex), from controllers/controllers.json
                                       (tools/update_controllers.py)
"""
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}


def validate(value, schema, path, errors):
    t = schema.get("type")
    if t and not isinstance(value, TYPES[t]):
        errors.append(f"{path}: expected {t}")
        return
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if "pattern" in schema and isinstance(value, str) and not re.search(schema["pattern"], value):
        errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                errors.append(f"{path}: missing {k}")
        for k, v in value.items():
            if k in props:
                validate(v, props[k], f"{path}.{k}", errors)
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unknown field {k}")
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            validate(v, schema["items"], f"{path}[{i}]", errors)


def load_folder(folder, schema_name, errors):
    with open(os.path.join(ROOT, "schema", schema_name), encoding="utf-8") as f:
        schema = json.load(f)
    items = []
    path = os.path.join(ROOT, folder)
    if not os.path.isdir(path):
        return items
    for name in sorted(os.listdir(path)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(path, name), encoding="utf-8") as f:
            try:
                g = json.load(f)
            except json.JSONDecodeError as e:
                errors.append(f"{folder}/{name}: {e}")
                continue
        validate(g, schema, f"{folder}/{name}", errors)
        if isinstance(g, dict) and str(g.get("id")) + ".json" != name:
            errors.append(f"{folder}/{name}: id {g.get('id')} differs from the file name")
        items.append(g)
    return items


def load():
    errors = []
    games = load_folder("games", "game.schema.json", errors)
    modules = load_folder("modules", "module.schema.json", errors)
    known = {m["id"] for m in modules}
    for g in games:
        for m in g.get("remaster", {}).get("modules", []):
            if m not in known:
                errors.append(f"games/{g['id']}.json: unknown module {m}")
    return games, modules, errors


def load_controllers():
    p = os.path.join(ROOT, "controllers", "controllers.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def build(games, modules, out):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE games(id TEXT PRIMARY KEY, title TEXT NOT NULL, entry TEXT NOT NULL);
        CREATE TABLE unavailable(id TEXT PRIMARY KEY, since TEXT NOT NULL, reason TEXT NOT NULL);
        CREATE TABLE franchises(id TEXT NOT NULL, name TEXT NOT NULL);
        CREATE INDEX franchises_name ON franchises(name);
        CREATE TABLE controls(id TEXT PRIMARY KEY, status TEXT NOT NULL);
        CREATE TABLE remasters(id TEXT PRIMARY KEY, pack TEXT NOT NULL, since TEXT NOT NULL);
        CREATE TABLE modules(id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, entry TEXT NOT NULL);
        CREATE TABLE module_variants(module TEXT NOT NULL, file TEXT NOT NULL, sha256 TEXT NOT NULL, game TEXT);
        CREATE INDEX module_variants_sha ON module_variants(sha256);
        CREATE TABLE controllers(id TEXT PRIMARY KEY, name TEXT NOT NULL, family TEXT NOT NULL, source TEXT NOT NULL);
    """)
    for g in games:
        gid = g["id"]
        con.execute("INSERT INTO games VALUES (?, ?, ?)", (gid, g["title"], json.dumps(g, ensure_ascii=False, separators=(",", ":"))))
        u = g.get("download", {}).get("unavailable")
        if u:
            con.execute("INSERT INTO unavailable VALUES (?, ?, ?)", (gid, u["since"], u["reason"]))
        for n in g.get("franchises", []):
            con.execute("INSERT INTO franchises VALUES (?, ?)", (gid, n))
        if "controls" in g:
            con.execute("INSERT INTO controls VALUES (?, ?)", (gid, g["controls"]["status"]))
        r = g.get("remaster")
        if r:
            con.execute("INSERT INTO remasters VALUES (?, ?, ?)", (gid, r["pack"], r["since"]))
    for m in modules:
        con.execute("INSERT INTO modules VALUES (?, ?, ?, ?)", (m["id"], m["name"], m["category"], json.dumps(m, ensure_ascii=False, separators=(",", ":"))))
        for v in m["variants"]:
            con.execute("INSERT INTO module_variants VALUES (?, ?, ?, ?)", (m["id"], v["file"], v["sha256"], v.get("game")))
    controllers = load_controllers()
    con.executemany("INSERT INTO controllers VALUES (?, ?, ?, ?)",
                    [(k, e["name"], e["family"], e["source"]) for k, e in controllers.get("controllers", {}).items()])
    meta = {
        "controllers": str(len(controllers.get("controllers", {}))),
        "controllerSources": json.dumps(controllers.get("sources", {})),
        "version": datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"),
        "schema": "1",
        "games": str(len(games)),
        "modules": str(len(modules)),
    }
    con.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
    con.commit()
    con.execute("VACUUM")
    con.close()
    os.replace(tmp, out)
    return meta


def main():
    games, modules, errors = load()
    for e in errors:
        print("error:", e, file=sys.stderr)
    if errors:
        sys.exit(1)
    if "--check" in sys.argv:
        print(f"ok: {len(games)} games, {len(modules)} modules")
        return
    out = os.path.join(ROOT, "dist", "miniweb-db.sqlite")
    meta = build(games, modules, out)
    print(f"{out}: {meta['games']} games, {meta['controllers']} controllers, version {meta['version']}")


if __name__ == "__main__":
    main()
