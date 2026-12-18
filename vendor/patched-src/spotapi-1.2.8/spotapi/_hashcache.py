"""spotdl-get patch: on-disk cache of Spotify web-player persisted-query hashes.

The cache file is SPOTDL_GET_CACHE/spotapi_hashes.json (default
XDG_CACHE_HOME/spotdl-get/spotapi_hashes.json). Only the compact list of
"name","query|mutation","sha256" triples is stored.
"""

import json
import os
import re
import time
from pathlib import Path

TTL = 24 * 3600
used_disk = False
_mem = None
force = False

_rx = re.compile(r'"([A-Za-z0-9_]+)","(query|mutation)","([0-9a-f]{64})"')


def cache_dir() -> Path:
    env = os.environ.get("SPOTDL_GET_CACHE")
    if env:
        return Path(env)
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "spotdl-get"


def _file() -> Path:
    return cache_dir() / "spotapi_hashes.json"


def compact(raw: str):
    uniq = {}
    for n, k, h in _rx.findall(raw):
        uniq[n] = (n, k, h)
    if not uniq:
        return None
    return ",".join('"%s","%s","%s"' % (n, k, h) for n, k, h in uniq.values())


def load():
    global _mem, used_disk, force
    if force:
        return None
    if _mem:
        used_disk = True
        return _mem
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
    except Exception:
        return None
    if d and time.time() - d.get("ts", 0) < TTL and d.get("raw"):
        _mem = d["raw"]
        used_disk = True
        return _mem
    return None


def save(compact_raw: str) -> None:
    global _mem, force
    _mem = compact_raw
    force = False
    try:
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".%d.tmp" % os.getpid())
        tmp.write_text(json.dumps({"ts": time.time(), "raw": compact_raw,
                                   "count": compact_raw.count('"query"') + compact_raw.count('"mutation"')}),
                       encoding="utf-8")
        os.replace(tmp, f)
    except Exception:
        pass


def invalidate() -> None:
    global _mem, force
    _mem = None
    force = True
    try:
        _file().unlink()
    except Exception:
        pass
