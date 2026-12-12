# miniWEB-db

Game data for [miniWEB](https://github.com/victoriemini/miniWEB), on top of the
[Flashpoint Archive](https://flashpointarchive.org) database.

Each file in `games/` is named after a Flashpoint game id and only adds to or corrects Flashpoint:
download problems, franchises, the game's engine, its controls, how to tell menus from gameplay, and the miniWEB
remaster pack. Nothing here copies whole Flashpoint records, and no game art or game files are stored here: `art`
lists the images a game has in [miniWEB-art](https://github.com/victoriemini/miniWEB-art).

## Files
- `schema/game.schema.json`: the fields of a game entry and what they mean.
- `games/<flashpoint id>.json`: one game.
- `scan/`: automatic scan of every Flashpoint game in miniWEB's catalog (`tools/scan_flashpoint.py`, no AI): game files
  with sha256 and what the SWFs show (stage, ActionScript, packages, loader classes, keyboard/mouse hints).
  `scan/summary.json` lists loader files, loader families and files shared between games. Hints, not checked data.
- `modules/<id>.json`: shared patch modules, fixes miniWEB applies to every game whose file matches a variant (file
  name and sha256), with or without a game pack. The patch files live in miniWEB (`assets/patches/_modules/<id>/`).
- `tools/build.py`: checks every entry against the schema and compiles `dist/miniweb-db.sqlite`, the file miniWEB
  reads (`python3 -I tools/build.py`, or `--check` to only validate). Standard library only.

- `controllers/controllers.json`: controller names and button layout families by USB vendor:product, imported from
  [retroarch-joypad-autoconfig](https://github.com/libretro/retroarch-joypad-autoconfig) (MIT) and
  [SDL_GameControllerDB](https://github.com/mdqinc/SDL_GameControllerDB) (zlib) by `tools/update_controllers.py`
  (their licenses are in `controllers/`). miniWEB runs it before each build, so every build ships the current data.

## Review levels
Every piece of data says how far it was reviewed, from a starting point to certainty:
`script` (automatic extraction: hashes and sizes are facts, interpretations are hints) → `local-ai` (draft by a
local model, e.g. `ai/`) → `ai` (reviewed by a strong model: Claude, Codex) → `human` (confirmed by a person; the
only 100% level). Game entries keep it in `review` (part → level); `scan/` is `script`, `ai/` is `local-ai`.
Nothing below `human` is taken as certain, even when it is probably right.

## Patch categories
`display` (screen fit, 16:9 to 1:1), `input` (gamepad navigation, remapping, on-screen gamepad, instructions with the
buttons), `translation`, `save` (progress), `cheats`, `fix` (bugs, loading screens), `graphics`, `audio`,
`achievements`.

## Controls status
`not-analyzed` → `documented` (keys read from the game's files) → `remapped` (miniWEB key map or pack) → `tested`
(played on a device). `hard`: remapping needs more than a key map.

## Contributing
Edit or add a file in `games/`, run `python3 -I tools/build.py --check`, and open a pull request.

## License
MIT (see `LICENSE`). Flashpoint data belongs to the Flashpoint Archive; games and their art belong to their owners.
