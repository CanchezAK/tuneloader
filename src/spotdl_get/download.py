# -*- coding: utf-8 -*-
"""Этап 3: yt-dlp (кэш cookies Chrome, стратегии с памятью) + ffmpeg + теги/обложка."""
import os, re, sys, time, shutil, tempfile, subprocess, threading
from pathlib import Path
from .common import say, COOKIES_F, is_youtube, LOCK

YTDLP_TIMEOUT = 90
COOKIE_MAX_AGE = 6 * 3600
GLOBAL_ERR = re.compile(r"Sign in to confirm|not a bot|cookies database|could not find chrome|cookie|"
                        r"timed out|таймаут|Connection|Network|Temporary failure|HTTP Error 429|"
                        r"Too Many Requests|Unable to download API page|Failed to resolve|HTTP Error 403|нет файла", re.I)
BOT_ERR = re.compile(r"Sign in to confirm|not a bot", re.I)
# ошибки конкретного ролика: другие стратегии не помогут — сразу ищем другой источник
VIDEO_ERR = re.compile(r"video is unavailable|Video unavailable|Private video|has been removed|"
                       r"not available in your country|blocked it in your country|copyright|DRM protected|"
                       r"account associated with this video has been terminated|Incomplete YouTube ID|"
                       r"is not a valid URL|HTTP Error 404", re.I)

# Проверено на AudioPC 17.12.2026: работает только с cookies Chrome (клиент по умолчанию).
STRATS = {
    "cookies-file": {"cookies": "file"},
    "cookies-browser": {"cookies": "browser"},
    "cookies-file-www": {"cookies": "file", "www": True},
    "no-cookies": {},
}


class Cookies:
    def __init__(self, browser="chrome"):
        self.browser = browser
        self.lock = threading.Lock()
        self.refreshed = False
        self.failed = False

    def ensure(self, force=False):
        with self.lock:
            fresh = COOKIES_F.exists() and time.time() - COOKIES_F.stat().st_mtime < COOKIE_MAX_AGE
            if fresh and not force:
                return COOKIES_F
            if force and self.refreshed:
                return COOKIES_F if COOKIES_F.exists() else None
            if self.failed and not force:
                return COOKIES_F if COOKIES_F.exists() else None
            t = time.time()
            try:
                from yt_dlp.cookies import extract_cookies_from_browser
                from http.cookiejar import MozillaCookieJar
                jar = extract_cookies_from_browser(self.browser)
                tmp = Path(str(COOKIES_F) + ".tmp")
                mj = MozillaCookieJar(str(tmp))
                n = 0
                for c in jar:
                    d = c.domain.lstrip(".")
                    if d.endswith(("youtube.com", "google.com", "youtu.be", "soundcloud.com")):
                        mj.set_cookie(c)
                        n += 1
                old = os.umask(0o077)
                try:
                    mj.save(ignore_discard=True, ignore_expires=True)
                finally:
                    os.umask(old)
                os.chmod(tmp, 0o600)
                os.replace(tmp, COOKIES_F)
                if force:
                    self.refreshed = True
                say(f"[3/3 yt-dlp] cookies Chrome экспортированы ({n} шт., {time.time() - t:.1f} с)")
            except Exception as e:
                self.failed = True
                say(f"[3/3 yt-dlp] не удалось экспортировать cookies Chrome: {type(e).__name__}: {str(e)[:150]}")
            return COOKIES_F if COOKIES_F.exists() else None


def _files(d):
    return [f for f in Path(d).iterdir() if f.is_file() and f.stat().st_size > 0
            and not f.name.endswith((".part", ".ytdl", ".txt"))]


class DownloadStage:
    def __init__(self, cfg, store, fmt, cookies):
        self.cfg, self.store, self.fmt, self.cookies = cfg, store, fmt, cookies

    def _run(self, url, sname, tmpdir):
        st = STRATS.get(sname, {})
        u = url.replace("music.youtube.com", "www.youtube.com") if st.get("www") else url
        args = []
        if st.get("cookies") == "file":
            src = self.cookies.ensure()
            if not src:
                return None, "нет файла cookies"
            dst = Path(tmpdir) / "cookies.txt"
            shutil.copy(src, dst)
            os.chmod(dst, 0o600)
            args = ["--cookies", str(dst)]
        elif st.get("cookies") == "browser":
            args = ["--cookies-from-browser", self.cookies.browser]
        args += st.get("args", [])
        fsel = "bestaudio[ext=m4a]/bestaudio/best" if self.fmt == "m4a" else "bestaudio/best"
        cmd = [sys.executable, "-m", "yt_dlp", "--no-playlist", "--no-warnings", "--socket-timeout", "15",
               "--retries", "2", "--fragment-retries", "2", "--concurrent-fragments", "4", "--no-progress",
               "--no-mtime", "-f", fsel, "-o", os.path.join(tmpdir, "audio.%(ext)s"), *args, u]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=YTDLP_TIMEOUT)
        except subprocess.TimeoutExpired:
            return None, f"таймаут {YTDLP_TIMEOUT} с"
        files = _files(tmpdir)
        if p.returncode == 0 and files:
            return files[0], None
        err = [l for l in (p.stderr or "").splitlines() if "ERROR" in l] or (p.stderr or "").strip().splitlines()[-1:]
        return None, (err[0] if err else f"код {p.returncode}")[:220]

    def fetch(self, url, tag):
        """-> (файл, стратегия, []) или (None, None, ошибки)"""
        yt = is_youtube(url)
        order = self.store.order("yt_strategy_order", list(STRATS)) if yt else ["plain"]
        errs = []
        for sname in order:
            for attempt in (1, 2):
                tmpdir = tempfile.mkdtemp(prefix="spotdl-get-")
                t = time.time()
                f, err = self._run(url, sname, tmpdir)
                if f:
                    keep = Path(tempfile.mkdtemp(prefix="spotdl-get-ok-")) / f.name
                    shutil.move(str(f), keep)
                    shutil.rmtree(tmpdir, ignore_errors=True)
                    say(f"{tag} [3/3 yt-dlp] «{sname}»: скачано за {time.time() - t:.1f} с")
                    if yt:
                        self.store.remember("yt_strategy_order", sname, list(STRATS))
                    return keep, sname, []
                shutil.rmtree(tmpdir, ignore_errors=True)
                say(f"{tag} [3/3 yt-dlp] «{sname}» не сработала ({time.time() - t:.1f} с): {err}")
                if attempt == 1 and sname == "cookies-file" and BOT_ERR.search(err or "") and not self.cookies.refreshed:
                    say(f"{tag} [3/3 yt-dlp] бот-проверка — обновляю cookies из Chrome и повторяю")
                    self.cookies.ensure(force=True)
                    continue
                errs.append(f"{sname}: {err}")
                if VIDEO_ERR.search(err or ""):
                    return None, None, errs
                break
        return None, None, errs

    # ------------------------------------------------------------ convert + tag
    def finalize(self, src, out, song, bitrate, url):
        from spotdl.utils.ffmpeg import convert
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(out.stem + ".part" + out.suffix)
        try:
            ok, err = convert(src, part, ffmpeg=self.cfg.get("ffmpeg") or "ffmpeg", output_format=self.fmt,
                              bitrate=bitrate, ffmpeg_args=self.cfg.get("ffmpeg_args"))
            if not ok or not part.exists() or part.stat().st_size == 0:
                msg = (err or {}).get("error") if isinstance(err, dict) else err
                raise RuntimeError(f"ffmpeg: {str(msg)[:200]}")
            tag_file(part, song, url, self.cfg)
            os.replace(part, out)
        finally:
            if part.exists():
                part.unlink()
            shutil.rmtree(Path(src).parent, ignore_errors=True)
        return out


def _sanitize(d, url):
    s = dict(d)
    s["genres"] = s.get("genres") or []
    s["disc_number"] = s.get("disc_number") or 1
    s["disc_count"] = s.get("disc_count") or s["disc_number"]
    s["track_number"] = s.get("track_number") or 1
    s["tracks_count"] = s.get("tracks_count") or s["track_number"]
    s["publisher"] = s.get("publisher") or ""
    s["album_artist"] = s.get("album_artist") or s.get("artist") or ""
    s["album_name"] = s.get("album_name") or s.get("name")
    s["url"] = s.get("url") or url
    s["isrc"] = s.get("isrc") or ""
    if not s.get("date") and s.get("year"):
        s["date"] = str(s["year"])
    s["date"] = s.get("date") or ""
    s["download_url"] = url
    return s


def tag_file(path, song, url, cfg):
    from .search import song_obj
    from spotdl.utils.metadata import embed_metadata
    s = _sanitize(song, url)
    path = Path(path)
    # spotdl определяет формат по расширению: временно даём файлу настоящее расширение
    real = path.with_name(path.name.replace(".part", ".tagging"))
    os.replace(path, real)
    try:
        try:
            embed_metadata(real, song_obj(s), id3_separator=cfg.get("id3_separator") or "/",
                           skip_album_art=bool(cfg.get("skip_album_art")))
            return
        except Exception as e:
            say(f"теги spotdl не записались ({type(e).__name__}: {str(e)[:120]}) — пишу упрощённые")
        _simple_tags(real, s)
    finally:
        os.replace(real, path)


def _simple_tags(path, s):
    import mutagen, requests
    f = mutagen.File(str(path), easy=True)
    if f is None:
        return
    for k, v in (("title", s.get("name")), ("artist", s.get("artists") and "/".join(s["artists"])),
                 ("album", s.get("album_name")), ("albumartist", s.get("album_artist")),
                 ("date", s.get("date")), ("tracknumber", str(s.get("track_number") or ""))):
        if v:
            try:
                f[k] = v
            except Exception:
                pass
    f.save()
    if not s.get("cover_url"):
        return
    try:
        data = requests.get(s["cover_url"], timeout=15).content
    except Exception:
        return
    ext = path.suffix.lower()
    if ext == ".mp3":
        from mutagen.id3 import ID3, APIC
        t = ID3(str(path))
        t.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=data))
        t.save()
    elif ext == ".flac":
        from mutagen.flac import FLAC, Picture
        a = FLAC(str(path)); pic = Picture(); pic.type = 3; pic.mime = "image/jpeg"; pic.data = data
        a.add_picture(pic); a.save()
    elif ext in (".opus", ".ogg"):
        import base64
        from mutagen.flac import Picture
        a = mutagen.File(str(path)); pic = Picture(); pic.type = 3; pic.mime = "image/jpeg"; pic.data = data
        a["metadata_block_picture"] = [base64.b64encode(pic.write()).decode()]; a.save()
    elif ext == ".m4a":
        from mutagen.mp4 import MP4, MP4Cover
        a = MP4(str(path)); a["covr"] = [MP4Cover(data, imageformat=MP4Cover.FORMAT_JPEG)]; a.save()
