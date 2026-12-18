# -*- coding: utf-8 -*-
"""Этап 1: метаданные Spotify. spotapi (с кэшем хэшей и жёсткими таймаутами) -> fallback embed/oembed."""
import os, re, json, time, socket, hashlib
from .common import (say, jload, jsave, LOCK, HASH_F, UA)

HTTP_TIMEOUT = 20
HTTP_TRIES = 3
ATTEMPT_BUDGET = 35
ATTEMPTS = 2
HASH_TTL = 24 * 3600
LIST_TTL = 12 * 3600

_hash = {"source": None, "force": False}
_patched = [False]


class SpotapiUnavailable(Exception):
    pass


# ------------------------------------------------------------------ input parsing
def resolve_short(url):
    import requests
    r = requests.get(url, headers={"User-Agent": UA}, timeout=15, allow_redirects=True)
    if "open.spotify.com" in r.url and re.search(r"/(track|album|playlist|artist)/", r.url):
        return r.url
    m = re.search(r"https://open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist|artist)/[A-Za-z0-9]{22}", r.text)
    if m:
        return m.group(0)
    raise ValueError(f"не удалось раскрыть короткую ссылку {url}")


def parse_input(raw):
    """-> (kind, id, url). kind: track|album|playlist|artist|query|bad"""
    s = raw.strip().strip("'\"").replace("\\", "")
    if re.search(r"(spotify\.link|spotify\.app\.link)/", s):
        try:
            s = resolve_short(s)
            say(f"короткая ссылка раскрыта -> {s}")
        except Exception as e:
            return "bad", None, f"{raw}: {e}"
    m = re.search(r"spotify\.com/(?:intl-[a-zA-Z-]+/)?(?:embed/)?(track|album|playlist|artist)/([A-Za-z0-9]{22})", s)
    if not m:
        m = re.match(r"spotify:(track|album|playlist|artist):([A-Za-z0-9]{22})$", s)
    if m:
        return m.group(1), m.group(2), f"https://open.spotify.com/{m.group(1)}/{m.group(2)}"
    if re.match(r"https?://", s):
        return "bad", None, f"{raw}: неподдерживаемая ссылка"
    return "query", None, s


# ------------------------------------------------------------------ spotapi hardening
def patch_network():
    """Правки spotapi/requests внесены прямо в vendored-исходники (vendor/).
    Здесь только задаём таймаут сокетов по умолчанию и передаём флаг обновления хэшей."""
    if _patched[0]:
        return
    _patched[0] = True
    socket.setdefaulttimeout(30)


def _tun():
    import spotapi.tunables as t
    return t


def _hc():
    import spotapi._hashcache as h
    return h


# ------------------------------------------------------------------ embed fallback
def fetch_embed(kind, sid):
    import requests
    url = f"https://open.spotify.com/embed/{kind}/{sid}"
    err = None
    for i in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=15)
            m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)<\/script>', r.text, re.S)
            if m:
                e = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
                if e:
                    return e
            err = f"HTTP {r.status_code}, нет __NEXT_DATA__"
        except Exception as ex:
            err = f"{type(ex).__name__}: {ex}"
        time.sleep(2)
    raise RuntimeError(f"embed {kind}/{sid}: {err}")


def oembed_title(url):
    import requests
    try:
        r = requests.get("https://open.spotify.com/oembed", params={"url": url}, headers={"User-Agent": UA}, timeout=10)
        return r.json().get("title")
    except Exception:
        return None


def big_cover(e):
    imgs = []
    vi = (e.get("visualIdentity") or {}).get("image") or []
    imgs += [(i.get("maxWidth") or 0, i["url"]) for i in vi if i.get("url")]
    ca = (e.get("coverArt") or {}).get("sources") or []
    imgs += [(i.get("width") or 0, i["url"]) for i in ca if i.get("url")]
    if not imgs:
        return None
    url = max(imgs)[1]
    for small in ("ab67616d00001e02", "ab67616d00004851"):
        url = url.replace(small, "ab67616d0000b273")
    return url


def _date(e):
    iso = ((e.get("releaseDate") or {}).get("isoString") or "")[:10]
    return iso or None


def song_from_embed(e, sid=None, album=None, pos=None, total=None):
    sid = sid or e.get("id") or (e.get("uri") or "").split(":")[-1]
    artists = [a["name"] for a in (e.get("artists") or []) if a.get("name")]
    if not artists and e.get("subtitle"):
        artists = [x.strip() for x in e["subtitle"].split(",") if x.strip()]
    if not artists:
        artists = ["Unknown"]
    name = e.get("name") or e.get("title")
    date = _date(e) or (album or {}).get("date")
    return dict(
        name=name, artists=artists, artist=artists[0], genres=[],
        disc_number=1, disc_count=1,
        album_name=(album or {}).get("name") or name,
        album_artist=(album or {}).get("artist") or artists[0],
        duration=int((e.get("duration") or 0) / 1000), year=int(date[:4]) if date else None, date=date,
        track_number=pos or 1, tracks_count=total or 1, song_id=sid,
        explicit=bool(e.get("isExplicit")), publisher="",
        url=f"https://open.spotify.com/track/{sid}", isrc=None,
        cover_url=big_cover(e) or (album or {}).get("cover"), copyright_text=None,
        album_id=(album or {}).get("id"), album_type=(album or {}).get("type"),
    )


def good_song(d):
    return bool(d and d.get("name") and d.get("artists") and d.get("duration"))


# ------------------------------------------------------------------ stage object
class SpotifyStage:
    def __init__(self, cfg, store, no_spotapi=False, refresh=False):
        self.cfg, self.store, self.refresh = cfg, store, refresh
        self.down = no_spotapi or os.environ.get("SPOTDL_GET_FORCE_SPOTAPI_FAIL") == "1"
        self.ready = False
        self.spot_lock = __import__("threading").Lock()

    def _init(self):
        if self.ready:
            return
        patch_network()
        import logging
        logging.disable(logging.CRITICAL)
        from spotdl.utils.spotify import SpotifyClient
        kw = dict(client_id=self.cfg.get("client_id", "5f573c9620494bae87890c0f08a60293"),
                  client_secret=self.cfg.get("client_secret", "212476d9b0f3472eaa762d90b19b0ba8"),
                  user_auth=False, no_cache=True, headless=True, max_retries=2)
        try:
            SpotifyClient.init(use_official_api=bool(self.cfg.get("use_official_api")), **kw)
        except TypeError:
            SpotifyClient.init(**kw)
        if self.refresh:
            _hc().force = True
        self.ready = True

    def call(self, what, fn, attempts=ATTEMPTS, budget=ATTEMPT_BUDGET):
        if os.environ.get("SPOTDL_GET_FORCE_SPOTAPI_FAIL") == "1":
            raise SpotapiUnavailable("принудительный отказ spotapi (тест)")
        if self.down:
            raise SpotapiUnavailable("spotapi отключён в этом запуске")
        # недавний сбой spotapi (<10 мин) — одна короткая попытка
        recent = time.time() - float(self.store.state.get("spotapi_fail_ts", 0)) < 600
        if recent:
            attempts, budget = 1, min(budget, 20)
        with self.spot_lock:
            if self.down:
                raise SpotapiUnavailable("spotapi отключён в этом запуске")
            self._init()
            last = None
            ATT = attempts
            for attempt in range(1, attempts + 1):
                _tun().DEADLINE = time.time() + budget
                try:
                    return fn()
                except Exception as e:
                    last = e
                    msg = f"{type(e).__name__}: {e} {getattr(e, 'error', '') or ''}".strip()
                    say(f"[1/3 Spotify] spotapi попытка {attempt}/{ATT} ({what}): {msg[:180]}")
                    net = ("RequestError" in type(e).__name__ or "timed out" in msg.lower()
                           or "лимит времени" in msg)
                    if not net and _hc().used_disk:
                        _hc().invalidate()
                        try:
                            import spotapi.client as _sc
                            _sc.BaseClient.raw_hashes = _sc._Undefined
                        except Exception:
                            pass
                    if attempt < attempts:
                        time.sleep(2)
                finally:
                    _tun().DEADLINE = None
            self.down = True
            with LOCK:
                self.store.state["spotapi_fail_ts"] = time.time()
            self.store.save_state()
            say("[1/3 Spotify] spotapi недоступен — в этом запуске дальше сразу использую embed")
            raise SpotapiUnavailable(str(last))

    # ---- track
    def track(self, tid):
        ent = self.store.track(tid)
        if good_song(ent.get("song")) and not self.refresh:
            s = ent["song"]
            say(f"[1/3 Spotify] из кэша: {s['artist']} - {s['name']}")
            return s
        url = f"https://open.spotify.com/track/{tid}"
        t = time.time()
        try:
            from spotdl.types.song import Song
            say("[1/3 Spotify] spotapi: запрашиваю трек…")
            d = self.call("трек", lambda: Song.from_url(url)).json
            src = "spotapi"
        except Exception:
            say("[1/3 Spotify] fallback: embed/track")
            d = song_from_embed(fetch_embed("track", tid), tid)
            src = "embed"
        self.store.update_track(tid, song=d, meta_source=src, meta_ts=time.time())
        say(f"[1/3 Spotify] {src}: {d['artist']} - {d['name']} ({time.time() - t:.1f} с)")
        return d

    def complete(self, tid):
        """Трек из списка без обложки/альбома/даты: полные данные через spotapi, иначе embed трека."""
        ent = self.store.track(tid)
        s = ent.get("song") or {}
        if s.get("cover_url") and s.get("album_name") and s.get("date"):
            return s
        if not self.down:
            try:
                from spotdl.types.song import Song
                d = self.call("доп. данные трека", lambda: Song.from_url(f"https://open.spotify.com/track/{tid}"),
                              attempts=1, budget=20).json
                self.store.update_track(tid, song=d, meta_source="spotapi", meta_ts=time.time())
                return d
            except Exception:
                pass
        if ent.get("meta_source") == "spotapi-list":
            ent["meta_source"] = "embed-list"
        return self.enrich(tid)

    def enrich(self, tid):
        """Для треков из embed-списка: дотянуть дату/обложку/артистов из embed трека (без spotapi)."""
        ent = self.store.track(tid)
        if ent.get("meta_source") != "embed-list":
            return ent.get("song")
        try:
            e = fetch_embed("track", tid)
            s = dict(ent["song"])
            full = song_from_embed(e, tid)
            s["artists"], s["artist"] = full["artists"], full["artist"]
            for k in ("date", "year"):
                if not s.get(k) and full.get(k):
                    s[k] = full[k]
            if not s.get("cover_url"):
                s["cover_url"] = full["cover_url"]
            self.store.update_track(tid, song=s, meta_source="embed")
            return s
        except Exception as ex:
            say(f"[1/3 Spotify] embed трека {tid} не получен ({ex}) — беру данные из списка")
            return ent.get("song")

    # ---- album / playlist
    def collection(self, kind, sid):
        key = f"{kind}:{sid}"
        L = self.store.lists.get(key)
        if L and not L.get("name"):
            L["name"] = oembed_title(f"https://open.spotify.com/{kind}/{sid}") or f"{kind}-{sid}"
        if L and not self.refresh and time.time() - L.get("ts", 0) < LIST_TTL:
            say(f"[1/3 Spotify] из кэша: {kind} «{L['name']}» ({len(L['ids'])} треков)")
            return L
        url = f"https://open.spotify.com/{kind}/{sid}"
        t = time.time()
        try:
            if kind == "playlist":
                from spotdl.types.playlist import Playlist as C
            else:
                from spotdl.types.album import Album as C
            say(f"[1/3 Spotify] spotapi: запрашиваю {kind}…")
            obj = self.call(kind, lambda: C.from_url(url, fetch_songs=False))
            ids = []
            for s in obj.songs:
                d = s.json
                ids.append(d["song_id"])
                ent = self.store.track(d["song_id"])
                if not (good_song(ent.get("song")) and ent.get("meta_source") == "spotapi"):
                    ent["song"] = d
                    ent["meta_source"] = "spotapi-list"
            L = {"name": obj.name or oembed_title(url) or f"{kind}-{sid}", "url": url, "ids": ids, "ts": time.time(), "source": "spotapi"}
        except Exception as ex:
            try:
                say(f"[1/3 Spotify] fallback: embed/{kind}")
                e = fetch_embed(kind, sid)
                tl = e.get("trackList") or []
                alb = None
                if kind == "album":
                    alb = {"name": e.get("name") or e.get("title"), "artist": e.get("subtitle"),
                           "cover": big_cover(e), "id": sid, "type": "album", "date": _date(e)}
                ids = []
                for i, it in enumerate(tl, 1):
                    tid = (it.get("uri") or "").split(":")[-1]
                    if not tid or it.get("entityType", "track") != "track":
                        continue
                    ids.append(tid)
                    ent = self.store.track(tid)
                    if not good_song(ent.get("song")):
                        ent["song"] = song_from_embed(it, tid, album=alb,
                                                      pos=i if kind == "album" else None,
                                                      total=len(tl) if kind == "album" else None)
                        ent["meta_source"] = "embed-list"
                name = e.get("name") or e.get("title") or oembed_title(url) or sid
                L = {"name": name, "url": url, "ids": ids, "ts": time.time(), "source": "embed"}
                if len(tl) >= 100 and kind == "playlist":
                    say("[1/3 Spotify] внимание: embed отдаёт максимум 100 треков плейлиста")
            except Exception as ex2:
                if L:
                    say(f"[1/3 Spotify] Spotify недоступен ({ex2}), беру список из кэша")
                    return L
                raise RuntimeError(f"spotapi: {ex}; embed: {ex2}")
        with LOCK:
            self.store.lists[key] = L
        self.store.save_lists()
        self.store.save_tracks()
        say(f"[1/3 Spotify] {L['source']}: {kind} «{L['name']}» — {len(L['ids'])} треков ({time.time() - t:.1f} с)")
        return L

    # ---- text query
    def query(self, text):
        qid = "q-" + hashlib.sha1(text.lower().encode()).hexdigest()[:16]
        ent = self.store.track(qid)
        if ent.get("alias") and good_song(self.store.track(ent["alias"]).get("song")) and not self.refresh:
            say(f"[1/3 Spotify] запрос «{text}» из кэша")
            return ent["alias"]
        try:
            from spotdl.types.song import Song
            say(f"[1/3 Spotify] spotapi: поиск «{text}»…")
            s = self.call("поиск", lambda: Song.from_search_term(text))
            d = s.json
            self.store.update_track(d["song_id"], song=d, meta_source="spotapi", meta_ts=time.time())
            self.store.update_track(qid, alias=d["song_id"])
            say(f"[1/3 Spotify] найдено: {d['artist']} - {d['name']}")
            return d["song_id"]
        except Exception:
            say(f"[1/3 Spotify] поиск в Spotify недоступен — ищу «{text}» напрямую на YouTube/SoundCloud")
            if not ent.get("song"):
                d = dict(name=text, artists=[""], artist="", genres=[], disc_number=1, disc_count=1,
                         album_name=text, album_artist="", duration=0, year=None, date=None,
                         track_number=1, tracks_count=1, song_id=qid, explicit=False, publisher="",
                         url="", isrc=None, cover_url=None, copyright_text=None)
                self.store.update_track(qid, song=d, meta_source="query", query=text)
            return qid
