"""Saved default settings and custom profiles, shared by every browser using this server."""
import json
import os
from pathlib import Path

SETTINGS_FILE = Path(__file__).resolve().parents[2] / "data/user/settings.json"


def load(path: Path = SETTINGS_FILE) -> dict:
    try:
        saved = json.loads(Path(path).read_text())
        return {"default": saved.get("default"), "profiles": list(saved.get("profiles", []))}
    except (OSError, ValueError, AttributeError):
        return {"default": None, "profiles": []}


def _save(settings: dict, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            json.loads(path.read_text())
        except ValueError:
            os.replace(path, path.with_suffix(".damaged"))  # keep it for hand repair
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2))
    os.replace(temporary, path)


def set_default(params: dict | None, path: Path = SETTINGS_FILE) -> None:
    _save({**load(path), "default": params}, path)


def put_profile(name: str, params: dict, path: Path = SETTINGS_FILE) -> None:
    settings = load(path)
    entry = {"name": name, "params": params}
    names = [p["name"] for p in settings["profiles"]]
    if name in names:
        settings["profiles"][names.index(name)] = entry
    else:
        settings["profiles"].append(entry)
    _save(settings, path)


def delete_profile(name: str, path: Path = SETTINGS_FILE) -> None:
    settings = load(path)
    settings["profiles"] = [p for p in settings["profiles"] if p["name"] != name]
    _save(settings, path)
