# -*- coding: utf-8 -*-
"""spotdl-get — надёжная загрузка треков/альбомов/плейлистов Spotify.

  [1/3 Spotify]  метаданные: spotapi (кэш хэшей, таймауты) -> fallback embed Spotify
  [2/3 поиск]    YouTube Music / YouTube (spotdl) -> yt-dlp ytsearch -> SoundCloud
  [3/3 yt-dlp]   скачивание (cookies браузера или файла, запоминание удачной стратегии) -> ffmpeg -> теги + обложка

Использование:
  spotdl-get <ссылка|spotify:URI|spotify.link|текст> [ещё...] [опции]
Опции:
  -d, --dir ПАПКА       куда сохранять (по умолчанию текущая папка)
  -o, --output ШАБЛОН   шаблон имени, напр. '{artists} - {title}.{output-ext}'
  --format FMT          mp3 | opus | m4a | flac | ogg | wav (по умолчанию из ~/.config/spotdl/config.json)
  --bitrate BR          128k, 192k, 320k...; для opus/m4a без указания — без перекодирования
  --threads N           параллельных треков (по умолчанию 3)
  --refresh             заново запросить Spotify (плейлист/трек/хэши)
  --no-spotapi          не использовать spotapi, сразу embed Spotify
  --no-m3u              не создавать .m3u8 для плейлистов/альбомов
  --refresh-cookies     заново экспортировать cookies из браузера
  --cookies-from-browser BROWSER
                        chrome | chromium | firefox | brave | edge | opera | vivaldi (по умолчанию chrome)
  --browser-profile ПАПКА
                        папка профиля браузера, можно с ~.
                        Пример для Chrome из Flatpak: ~/.var/app/com.google.Chrome/config/google-chrome
                        Если не указано и обычный каталог браузера не найден, программа сама
                        проверяет типичные пути Flatpak (Chrome, Chromium, Firefox, Brave).
  --cookies FILE        файл cookies.txt в формате Netscape (экспорт из браузера).
                        Если заданы и файл, и браузер, используется файл.
  --reset-strategy      забыть запомненные удачные стратегии
  --update              обновить yt-dlp (и deno) внутри окружения tuneloader
  --update-all          то же, что --update (spotdl входит в состав программы)
  -V, --version         версии программы и компонентов
"""
import os, sys, time, shutil, subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from .common import say, Store, load_config, vid_of, is_youtube, elapsed, LOCK, HOME, setup_environment
from . import spotify as sp
from .search import SearchStage, song_obj
from .download import DownloadStage, Cookies, GLOBAL_ERR
from .cookies import CookieError, validate_cookies_file, resolve_browser_profile, normalize_browser

MAX_ALT_ROUNDS = 4
TRACK_BUDGET = 240


def do_update(all_=False):
    """Обновить yt-dlp (и yt-dlp-ejs) внутри своего venv. spotdl/spotapi зафиксированы в репозитории."""
    from .common import INSTALL_DIR
    pkgs = ["yt-dlp[default]", "yt-dlp-ejs"]
    print("Обновляю:", ", ".join(pkgs), "(из PyPI, внутри окружения tuneloader)", flush=True)
    rc = subprocess.call([sys.executable, "-m", "pip", "install", "-U", "--upgrade-strategy", "only-if-needed", *pkgs])
    # deno: если он лежит в каталоге установки, пробуем обновить и его
    deno_local = INSTALL_DIR / "bin" / "deno"
    if deno_local.exists() and not (INSTALL_DIR / "bin" / ".deno-system").exists():
        subprocess.call([str(deno_local), "upgrade", "-q"])
    if all_:
        print("spotdl и spotapi входят в состав tuneloader с исправлениями и через PyPI не обновляются.\n"
              "Для обновления всей программы: git pull в папке репозитория и ./install.sh", flush=True)
    subprocess.call([sys.executable, "-c",
                     "import yt_dlp, importlib.metadata as m; print('yt-dlp', yt_dlp.version.__version__, '| spotdl', m.version('spotdl'))"])
    print("Готово." if rc == 0 else "Обновление завершилось с ошибкой.", flush=True)
    return rc


def show_version():
    import importlib.metadata as m
    from . import __version__
    parts = ["tuneloader " + __version__]
    for pkg in ("spotdl", "spotapi", "yt-dlp", "mutagen"):
        try:
            parts.append(f"{pkg} {m.version(pkg)}")
        except Exception:
            parts.append(f"{pkg} ?")
    parts.append("python " + sys.version.split()[0])
    ff = shutil.which("ffmpeg")
    dn = shutil.which("deno")
    parts.append(f"ffmpeg: {ff or 'НЕТ'}")
    parts.append(f"deno: {dn or 'нет'}")
    print(" | ".join(parts))


def parse_args(argv):
    o = {"inputs": [], "dir": None, "output": None, "format": None, "bitrate": None, "threads": None,
         "refresh": False, "m3u": True, "reset": False, "no_spotapi": False, "refresh_cookies": False,
         "cookies": None, "browser": "chrome", "browser_profile": None}

    def take(flag, inline=None):
        if inline is not None:
            if inline == "":
                print(f"spotdl-get: у {flag} нужно значение", file=sys.stderr)
                sys.exit(2)
            return inline
        val = next(it, None)
        if val is None or (isinstance(val, str) and val.startswith("-") and flag not in ("-o", "--output")):
            print(f"spotdl-get: у {flag} нужно значение", file=sys.stderr)
            sys.exit(2)
        return val

    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__); sys.exit(0)
        elif a in ("-V", "--version"):
            show_version(); sys.exit(0)
        elif a == "--update":
            sys.exit(do_update(False))
        elif a == "--update-all":
            sys.exit(do_update(True))
        elif a in ("-o", "--output"):
            o["output"] = take(a)
        elif a.startswith("--output="):
            o["output"] = a.split("=", 1)[1]
        elif a in ("-d", "--dir"):
            o["dir"] = take(a)
        elif a.startswith("--dir="):
            o["dir"] = a.split("=", 1)[1]
        elif a == "--format":
            o["format"] = (take(a) or "mp3").lower()
        elif a.startswith("--format="):
            o["format"] = (a.split("=", 1)[1] or "mp3").lower()
        elif a == "--bitrate":
            o["bitrate"] = take(a)
        elif a.startswith("--bitrate="):
            o["bitrate"] = a.split("=", 1)[1]
        elif a in ("--threads", "-t"):
            o["threads"] = max(1, int(take(a)))
        elif a.startswith("--threads="):
            o["threads"] = max(1, int(a.split("=", 1)[1]))
        elif a == "--refresh":
            o["refresh"] = True
        elif a == "--no-m3u":
            o["m3u"] = False
        elif a == "--m3u":
            o["m3u"] = True
        elif a == "--playlist-numbering":
            pass
        elif a == "--reset-strategy":
            o["reset"] = True
        elif a == "--no-spotapi":
            o["no_spotapi"] = True
        elif a == "--refresh-cookies":
            o["refresh_cookies"] = True
        elif a == "--cookies":
            o["cookies"] = take(a)
        elif a.startswith("--cookies="):
            o["cookies"] = take(a, a.split("=", 1)[1])
        elif a == "--cookies-from-browser":
            o["browser"] = take(a)
        elif a.startswith("--cookies-from-browser="):
            o["browser"] = take(a, a.split("=", 1)[1])
        elif a in ("--browser-profile", "--cookies-from-browser-profile"):
            o["browser_profile"] = take(a)
        elif a.startswith("--browser-profile="):
            o["browser_profile"] = take(a, a.split("=", 1)[1])
        elif a.startswith("--cookies-from-browser-profile="):
            o["browser_profile"] = take(a, a.split("=", 1)[1])
        elif a == "download":
            continue
        elif a.startswith("-"):
            print(f"spotdl-get: опция {a} не поддерживается, пропускаю", file=sys.stderr)
        else:
            o["inputs"].append(a)
    spec = (o.get("browser") or "chrome").strip()
    if ":" in spec:
        name, _, rest = spec.partition(":")
        o["browser"] = name
        if rest and not o["browser_profile"]:
            o["browser_profile"] = rest
    return o


def main(argv=None):
    setup_environment()
    o = parse_args(sys.argv[1:] if argv is None else argv)
    if not o["inputs"]:
        print(__doc__)
        return 2
    if o["dir"]:
        d = Path(os.path.expanduser(o["dir"]))
        d.mkdir(parents=True, exist_ok=True)
        os.chdir(d)
    cfg = load_config()
    fmt = o["format"] or (cfg.get("format") or "mp3").lower()
    if o["bitrate"]:
        bitrate = None if o["bitrate"] in ("auto", "disable") else o["bitrate"]
    elif fmt in ("opus", "m4a", "flac", "wav"):
        bitrate = None
    else:
        bitrate = cfg.get("bitrate") or "128k"
    threads = o["threads"] or min(int(cfg.get("threads") or 3), 4)

    store = Store()
    if o["reset"]:
        store.state = {}
        store.save_state()
    try:
        browser = normalize_browser(o["browser"])
        if o["cookies"]:
            cookie_path = validate_cookies_file(o["cookies"])
            say(f"cookies: файл {cookie_path} (файл важнее браузера)")
            if o["browser_profile"] or o["refresh_cookies"] or browser != "chrome":
                say("cookies: указан файл — браузер и --refresh-cookies не используются")
        else:
            cookie_path = None
            if o["browser_profile"]:
                resolve_browser_profile(browser, o["browser_profile"])
    except CookieError as e:
        print(f"spotdl-get: {e}", file=sys.stderr)
        return 2
    sp.patch_network()
    import logging
    logging.disable(logging.CRITICAL)

    spot = sp.SpotifyStage(cfg, store, no_spotapi=o["no_spotapi"], refresh=o["refresh"])
    search = SearchStage(cfg, store, fmt)
    cookies = Cookies(browser=browser, profile=o["browser_profile"], cookie_file=cookie_path)
    if o["refresh_cookies"] and not cookies.uses_file:
        cookies.ensure(force=True)
    dl = DownloadStage(cfg, store, fmt, cookies)

    from spotdl.utils.formatter import create_file_name, sanitize_string
    tmpl_single = o["output"] or cfg.get("output") or "{artists} - {title}.{output-ext}"
    tmpl_list = o["output"] or "{list-name}/{list-position} - {artists} - {title}.{output-ext}"

    # ---------------- Stage 1: собрать задания
    jobs, lists, failures = [], [], []
    for raw in o["inputs"]:
        kind, sid, url = sp.parse_input(raw)
        if kind == "bad":
            failures.append(url)
            continue
        if kind in ("track", "album", "playlist") and url != raw:
            say(f"ссылка нормализована -> {url}")
        try:
            if kind == "track":
                spot.track(sid)
                jobs.append((sid, None))
            elif kind in ("album", "playlist"):
                L = spot.collection(kind, sid)
                n = len(L["ids"])
                for pos, tid in enumerate(L["ids"], 1):
                    jobs.append((tid, {"name": L["name"], "url": L["url"], "pos": pos, "len": n}))
                lists.append(L)
            elif kind == "query":
                jobs.append((spot.query(url), None))
            else:
                failures.append(f"{raw}: тип «{kind}» не поддерживается (нужен трек, альбом или плейлист)")
        except Exception as e:
            failures.append(f"{raw}: Spotify: {type(e).__name__}: {e}")

    total = len(jobs)
    done = [0]

    def progress():
        with LOCK:
            done[0] += 1
            say(f"[прогресс] {done[0]}/{total}")

    # ---------------- Stage 2+3 на трек
    def process(job):
        tid, li = job
        try:
            return _process(tid, li)
        except Exception as e:
            import traceback
            traceback.print_exc()
            return tid, None, f"внутренняя ошибка: {type(e).__name__}: {e}"
        finally:
            progress()

    def _process(tid, li):
        ent = store.track(tid)
        song = dict(ent.get("song") or {})
        if li:
            song.update(list_name=li["name"], list_url=li["url"], list_position=li["pos"], list_length=li["len"])
        need_more = li and ent.get("meta_source") in ("spotapi-list", "embed-list") and not (
            song.get("cover_url") and song.get("album_name") and song.get("date"))
        if ent.get("yt_title") and ent.get("meta_source") == "query":
            song["name"] = ent["yt_title"]
            song["artists"] = [ent.get("yt_uploader") or ""]
            song["artist"] = ent.get("yt_uploader") or ""
        label = f"{song.get('artist')} - {song.get('name')}".strip(" -")
        tag = f"«{label}»" if not li else f"{li['pos']:>3}/{li['len']} «{label}»"
        tmpl = tmpl_list if li else tmpl_single
        out = Path(create_file_name(song_obj(sp_sanitize(song)), tmpl, fmt,
                                    restrict=cfg.get("restrict"), file_name_length=cfg.get("max_filename_length")))
        if out.exists() and out.stat().st_size > 0:
            say(f"{tag}: уже есть — пропускаю")
            return tid, out, None
        if need_more:
            song = dict(spot.complete(tid) or song)
            song.update(list_name=li["name"], list_url=li["url"], list_position=li["pos"], list_length=li["len"])
            out = Path(create_file_name(song_obj(sp_sanitize(song)), tmpl, fmt,
                                        restrict=cfg.get("restrict"), file_name_length=cfg.get("max_filename_length")))
        t0 = time.time()
        url = ent.get("yt_url")
        if url:
            say(f"{tag} [2/3 поиск] из кэша: {url}")
        rounds, errs_all, tried_sc = 0, [], False
        only = None
        while True:
            if not url:
                exclude = set(ent.get("bad_ids", []))
                url, src, extra = search.find(tid, song, tag, exclude, only=only)
                if not url and only == ["scsearch"] and time.time() - t0 < TRACK_BUDGET:
                    # SoundCloud не помог — последний шанс: другие ролики YouTube через ytsearch
                    yb = ent.get("yt_url_youtube")
                    if yb:
                        ent.setdefault("bad_ids", []).append(vid_of(yb))
                    only = ["ytsearch"]
                    say(f"{tag}: на SoundCloud нет — пробую другие ролики YouTube")
                    url, src, extra = search.find(tid, song, tag, set(ent.get("bad_ids", [])), only=only)
                if not url:
                    return tid, None, "аудио не найдено" + (f"; ошибки загрузки: {' | '.join(errs_all)[:400]}" if errs_all else "")
                upd = {"yt_url": url, "yt_source": src}
                if extra:
                    upd.update(yt_title=extra.get("title"), yt_uploader=extra.get("uploader"), alts=extra.get("alts"),
                               alts_src=[src])
                    if ent.get("meta_source") == "query":
                        song["name"] = extra.get("title") or song["name"]
                        song["artists"] = [extra.get("uploader") or ""]
                        song["artist"] = extra.get("uploader") or ""
                store.update_track(tid, **upd)
            f, strat, errs = dl.fetch(url, tag)
            if f:
                break
            errs_all += errs
            bad = vid_of(url) if is_youtube(url) else url
            with LOCK:
                ent.setdefault("bad_ids", [])
                if all(GLOBAL_ERR.search(e.split(": ", 1)[-1]) for e in errs) and is_youtube(url):
                    # YouTube недоступен целиком (бот-проверка/cookies/сеть) — другое видео не поможет, пробуем SoundCloud
                    if tried_sc:
                        store.save_tracks()
                        return tid, None, "YouTube недоступен: " + " | ".join(errs)[:400]
                    tried_sc = True
                    only = ["scsearch"]
                    say(f"{tag}: YouTube недоступен целиком — пробую SoundCloud (без Spotify)")
                    ent["yt_url_youtube"] = url
                else:
                    if bad not in ent["bad_ids"]:
                        ent["bad_ids"].append(bad)
                    say(f"{tag}: {url} не скачивается — ищу другой источник (без Spotify)")
                ent.pop("yt_url", None)
            store.save_tracks()
            rounds += 1
            if rounds > MAX_ALT_ROUNDS or time.time() - t0 > TRACK_BUDGET:
                return tid, None, "все источники не сработали: " + " | ".join(errs_all)[:400]
            url = None
            # запасные кандидаты из прошлого поиска — без нового поиска
            if only is None or only == ent.get("alts_src"):
                for alt in ent.get("alts") or []:
                    key = vid_of(alt) if is_youtube(alt) else alt
                    if key not in ent.get("bad_ids", []) and not (only == ["scsearch"] and is_youtube(alt)):
                        url = alt
                        say(f"{tag} [2/3 поиск] запасной кандидат из кэша: {alt}")
                        store.update_track(tid, yt_url=alt)
                        break
        try:
            dl.finalize(f, out, song, bitrate, url)
        except Exception as e:
            return tid, None, f"конвертация/теги: {type(e).__name__}: {e}"
        store.update_track(tid, file=str(out.resolve()), done_ts=time.time(), yt_url=url)
        say(f"{tag}: готово -> {out} ({out.stat().st_size / 1e6:.1f} МБ, {time.time() - t0:.1f} с, «{strat}»)")
        return tid, out, None

    results = {}
    if jobs:
        say(f"заданий: {total}, потоков: {threads}, формат: {fmt}" + (f" {bitrate}" if bitrate else " (без перекодирования)" if fmt in ("opus", "m4a") else ""))
        with ThreadPoolExecutor(max_workers=threads) as ex:
            for tid, out, err in ex.map(process, jobs):
                results[tid] = (out, err)
                if err:
                    nm = store.track(tid).get("song") or {}
                    failures.append(f"{nm.get('artist', '')} - {nm.get('name', tid)} ({nm.get('url') or tid}): {err}")

    if o["m3u"]:
        for L in lists:
            lines = ["#EXTM3U"]
            for tid in L["ids"]:
                out = results.get(tid, (None, None))[0]
                if out:
                    lines.append(os.path.relpath(Path(out).resolve(), Path.cwd()))
            if len(lines) > 1:
                name = sanitize_string(L["name"]) + ".m3u8"
                Path(name).write_text("\n".join(lines) + "\n", encoding="utf-8")
                say(f"плейлист: {name} ({len(lines) - 1} треков)")

    ok = sum(1 for v in results.values() if v[0])
    log = Path.cwd() / "spotdl-failed.log"
    print("=" * 60, flush=True)
    if failures:
        log.write_text("\n".join(failures) + "\n", encoding="utf-8")
        print(f"spotdl-get: готово {ok} из {total}, ошибок {len(failures)}, время {elapsed():.0f} с.")
        for x in failures[:15]:
            print("  -", x[:300])
        print(f"Подробности: {log}")
        print("Повторный запуск продолжит с места остановки (Spotify и найденные ссылки берутся из кэша).")
        return 1
    if log.exists():
        log.unlink()
    print(f"spotdl-get: всё готово ({ok} из {total}), время {elapsed():.0f} с. Папка: {Path.cwd()}")
    return 0


def sp_sanitize(song):
    from .download import _sanitize
    return _sanitize(song, song.get("url") or "")


def run():
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nпрервано (кэш сохранён — можно перезапустить)", flush=True)
        sys.exit(130)
