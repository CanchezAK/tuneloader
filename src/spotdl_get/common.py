# -*- coding: utf-8 -*-
"""Общие пути, кэш, вывод."""
import os, sys, json, time, threading, re
from pathlib import Path

HOME = Path.home()
XDG_CACHE = Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache")
XDG_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
XDG_DATA = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share")
CACHE = Path(os.environ.get("SPOTDL_GET_CACHE") or XDG_CACHE / "spotdl-get")
CACHE.mkdir(parents=True, exist_ok=True)
TRACKS_F = CACHE / "tracks.json"
LISTS_F = CACHE / "lists.json"
HASH_F = CACHE / "spotapi_hashes.json"
STATE_F = CACHE / "state.json"
COOKIES_F = CACHE / "chrome_cookies.txt"
COOKIES_META_F = CACHE / "cookies_meta.json"
CONFIG_DIR = XDG_CONFIG / "spotdl-get"
CONFIG_F = XDG_CONFIG / "spotdl" / "config.json"
CONFIG_F2 = HOME / ".spotdl" / "config.json"
# Каталог установки (venv, ffmpeg/deno): ~/.local/share/tuneloader
INSTALL_DIR = Path(os.environ.get("TUNELOADER_HOME") or XDG_DATA / "tuneloader")
TOOLS_BIN = INSTALL_DIR / "bin"


def setup_environment():
    """Добавить локальные ffmpeg/deno из каталога установки в PATH и отключить цвет, если надо."""
    tb = str(TOOLS_BIN)
    parts = os.environ.get("PATH", "").split(os.pathsep)
    if TOOLS_BIN.is_dir() and tb not in parts:
        os.environ["PATH"] = tb + os.pathsep + os.environ.get("PATH", "")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

LOCK = threading.RLock()
_PRINT = threading.Lock()
T0 = time.time()

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


def elapsed():
    return time.time() - T0


def say(msg):
    with _PRINT:
        print(f"[{elapsed():6.1f}s] {msg}", flush=True)


def jload(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def jsave(p, data):
    tmp = Path(str(p) + f".{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


class Store:
    """Потокобезопасный кэш: tracks.json, lists.json, state.json."""

    def __init__(self):
        self.tracks = jload(TRACKS_F, {})
        self.lists = jload(LISTS_F, {})
        self.state = jload(STATE_F, {})

    def track(self, tid):
        with LOCK:
            return self.tracks.setdefault(tid, {})

    def update_track(self, tid, **kw):
        with LOCK:
            ent = self.tracks.setdefault(tid, {})
            for k, v in kw.items():
                if v is None:
                    ent.pop(k, None)
                else:
                    ent[k] = v
            jsave(TRACKS_F, self.tracks)
            return ent

    def save_tracks(self):
        with LOCK:
            jsave(TRACKS_F, self.tracks)

    def save_lists(self):
        with LOCK:
            jsave(LISTS_F, self.lists)

    def save_state(self):
        with LOCK:
            jsave(STATE_F, self.state)

    LEGACY = {"cookies-chrome": "cookies-file", "cookies-chrome-www": "cookies-file-www"}

    def order(self, key, allowed):
        with LOCK:
            cur = []
            for x in self.state.get(key, []):
                x = self.LEGACY.get(x, x)
                if x in allowed and x not in cur:
                    cur.append(x)
        return cur + [x for x in allowed if x not in cur]

    def remember(self, key, winner, allowed):
        with LOCK:
            cur = self.order(key, allowed)
            self.state[key] = [winner] + [x for x in cur if x != winner]
            wins = self.state.setdefault("wins", {})
            wins[winner] = wins.get(winner, 0) + 1
            self.state["last_" + key] = {"name": winner, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
            jsave(STATE_F, self.state)


def load_config():
    for f in (CONFIG_F, CONFIG_F2):
        if f.exists():
            return jload(f, {})
    return {}


def vid_of(url):
    m = re.search(r"(?:v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else (url or "")


def is_youtube(url):
    return bool(re.search(r"(youtube\.com|youtu\.be)", url or ""))
