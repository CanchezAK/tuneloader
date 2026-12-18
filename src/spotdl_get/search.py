# -*- coding: utf-8 -*-
"""Этап 2: поиск аудио. spotdl YouTube Music / YouTube -> yt-dlp ytsearch -> SoundCloud scsearch."""
import re, sys, time, subprocess, threading, dataclasses
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FTimeout
from .common import say, vid_of

SPOTDL_PROVIDERS = ["youtube-music", "youtube"]
FALLBACKS = ["ytsearch", "scsearch"]
PROVIDER_TIMEOUT = 60
SEARCH_TIMEOUT = 45
BAD_WORDS = ["slowed", "reverb", "sped up", "speed up", "nightcore", "remix", "cover", "karaoke", "8d",
             "instrumental", "minus", "минус", "кавер", "ремикс", "live", "концерт", "acoustic", "bass boosted"]

_pool = ThreadPoolExecutor(max_workers=8)
_local = threading.local()
_patched = [False]


def song_obj(d):
    from spotdl.types.song import Song
    names = {f.name for f in dataclasses.fields(Song)}
    return Song(**{k: v for k, v in d.items() if k in names})


def norm(s):
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    return re.sub(r"[^\w]+", " ", s).strip()


def score(song, title, uploader, duration):
    name, artist = norm(song.get("name")), norm(song.get("artist"))
    t, up = norm(title), norm(uploader)
    if not name:
        return 0
    name_sim = max(SequenceMatcher(None, name, t).ratio(), 1.0 if name in t else 0)
    art = 1.0 if artist and (artist in t or artist in up or SequenceMatcher(None, artist, up).ratio() > 0.7) else 0
    sdur = song.get("duration") or 0
    dscore = 0.5
    if sdur and duration:
        diff = abs(float(duration) - sdur)
        if diff > max(12, 0.12 * sdur):
            return 0
        dscore = 1 - diff / max(12, 0.12 * sdur)
    pen = 0
    raw_t, raw_n = (title or "").lower(), (song.get("name") or "").lower()
    for w in BAD_WORDS:
        if w in raw_t and w not in raw_n:
            pen += 45
    if not artist:  # текстовый запрос без исполнителя
        art = 1
    return name_sim * 55 + art * 25 + dscore * 20 - pen


def run_timeout(fn, timeout):
    return _pool.submit(fn).result(timeout=timeout)


class SearchStage:
    def __init__(self, cfg, store, fmt):
        self.cfg, self.store, self.fmt = cfg, store, fmt

    def _provider(self, name):
        d = getattr(_local, "prov", None)
        if d is None:
            d = _local.prov = {}
        if name not in d:
            if name == "youtube-music":
                from spotdl.providers.audio.ytmusic import YouTubeMusic as P
            else:
                from spotdl.providers.audio.youtube import YouTube as P
            d[name] = P(output_format=self.fmt, filter_results=bool(self.cfg.get("filter_results", True)),
                        yt_dlp_args="--socket-timeout 15")
        return d[name]

    def _spotdl_search(self, name, song, exclude):
        prov = self._provider(name)
        orig = type(prov).get_results

        def filtered(self_, *a, **k):
            return [r for r in orig(self_, *a, **k) if vid_of(r.url) not in exclude]
        prov.get_results = filtered.__get__(prov)
        try:
            url = prov.search(song_obj(song))
        finally:
            del prov.get_results
        return (url, None) if url and vid_of(url) not in exclude else (None, None)

    def _ytdlp_search(self, prefix, song, exclude):
        q = f"{song['artist']} - {song['name']}" if song.get("artist") else song["name"]
        cmd = [sys.executable, "-m", "yt_dlp", "--flat-playlist", "--no-warnings", "--socket-timeout", "15",
               "--print", "%(webpage_url)s\t%(title)s\t%(duration)s\t%(uploader)s", f"{prefix}6:{q}"]
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=SEARCH_TIMEOUT)
        cands = []
        for line in p.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 4 or not parts[0].startswith("http"):
                continue
            url, title, dur, up = parts[:4]
            if url in exclude or vid_of(url) in exclude:
                continue
            try:
                dur = float(dur)
            except ValueError:
                dur = None
            sc = score(song, title, up, dur)
            if sc >= 45:
                cands.append((sc, url, title, up))
        cands.sort(reverse=True)
        if not cands:
            return None, None
        best = cands[0]
        return best[1], {"title": best[2], "uploader": best[3], "alts": [c[1] for c in cands[1:4]]}

    def find(self, tid, song, tag, exclude, only=None):
        """-> (url, источник, extra)"""
        if only:
            order = only
        elif not song.get("artist"):  # текстовый запрос без Spotify
            order = FALLBACKS
        else:
            # YouTube Music (ISRC + точный подбор) -> ytsearch (быстро) -> spotdl YouTube -> SoundCloud
            first = self.store.order("provider_order", SPOTDL_PROVIDERS)
            order = [first[0], "ytsearch"] + [p for p in first[1:]] + ["scsearch"]
        for name in order:
            t = time.time()
            try:
                if name in SPOTDL_PROVIDERS:
                    url, extra = run_timeout(lambda: self._spotdl_search(name, song, exclude), PROVIDER_TIMEOUT)
                else:
                    url, extra = self._ytdlp_search(name, song, exclude)
            except FTimeout:
                say(f"{tag} [2/3 поиск] {name}: таймаут {PROVIDER_TIMEOUT} с")
                continue
            except subprocess.TimeoutExpired:
                say(f"{tag} [2/3 поиск] {name}: таймаут {SEARCH_TIMEOUT} с")
                continue
            except Exception as e:
                say(f"{tag} [2/3 поиск] {name}: ошибка {type(e).__name__}: {str(e)[:150]}")
                continue
            if url:
                say(f"{tag} [2/3 поиск] {name}: {url} ({time.time() - t:.1f} с)")
                if name in SPOTDL_PROVIDERS:
                    self.store.remember("provider_order", name, SPOTDL_PROVIDERS)
                return url, name, extra
            say(f"{tag} [2/3 поиск] {name}: не найдено ({time.time() - t:.1f} с)")
        return None, None, None
