# -*- coding: utf-8 -*-
"""Cookies для yt-dlp: браузер (в т.ч. Flatpak), свой путь профиля, файл Netscape."""
import os, time, threading
from pathlib import Path
from .common import say, COOKIES_F, COOKIES_META_F, CONFIG_DIR, HOME, XDG_CONFIG, jload, jsave

COOKIE_MAX_AGE = 6 * 3600
SUPPORTED_BROWSERS = ("chrome", "chromium", "firefox", "brave", "edge", "opera", "vivaldi")
NETSCAPE_HEADERS = ("# Netscape HTTP Cookie File", "# HTTP Cookie File")
PASTED_COOKIES_F = CONFIG_DIR / "cookies.txt"

# Обычные каталоги профиля и запасные пути Flatpak (Bazzite и другие immutable-системы).
# yt-dlp сам ищет Firefox в Flatpak, но Chromium/Chrome/Brave — нет.
_DEFAULT_BROWSER_DIRS = {
    "chrome": (XDG_CONFIG / "google-chrome",),
    "chromium": (XDG_CONFIG / "chromium",),
    "brave": (XDG_CONFIG / "BraveSoftware" / "Brave-Browser",),
    "firefox": (XDG_CONFIG / "mozilla" / "firefox", HOME / ".mozilla" / "firefox"),
    "edge": (XDG_CONFIG / "microsoft-edge",),
    "opera": (XDG_CONFIG / "opera",),
    "vivaldi": (XDG_CONFIG / "vivaldi",),
}
_FLATPAK_BROWSER_DIRS = {
    "chrome": (
        HOME / ".var" / "app" / "com.google.Chrome" / "config" / "google-chrome",
        HOME / ".var" / "app" / "com.google.Chrome",
    ),
    "chromium": (
        HOME / ".var" / "app" / "org.chromium.Chromium" / "config" / "chromium",
        HOME / ".var" / "app" / "org.chromium.Chromium",
    ),
    "brave": (
        HOME / ".var" / "app" / "com.brave.Browser" / "config" / "BraveSoftware" / "Brave-Browser",
        HOME / ".var" / "app" / "com.brave.Browser",
    ),
    "firefox": (
        HOME / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
        HOME / ".var" / "app" / "org.mozilla.firefox" / "config" / "mozilla" / "firefox",
    ),
}


class CookieError(ValueError):
    """Понятная ошибка про cookies: нет файла, неверный формат, неизвестный браузер."""


def expand_user_path(path):
    """Раскрыть ~ и переменные окружения, вернуть абсолютный Path или None."""
    if path is None:
        return None
    text = str(path).strip()
    if not text:
        return None
    return Path(os.path.expandvars(os.path.expanduser(text))).expanduser()


def normalize_browser(name):
    browser = (name or "chrome").strip().lower()
    if browser not in SUPPORTED_BROWSERS:
        raise CookieError(
            f"неизвестный браузер «{name}». Доступны: {', '.join(SUPPORTED_BROWSERS)}")
    return browser


def _dir_exists(path):
    try:
        return path is not None and Path(path).is_dir()
    except OSError:
        return False


def default_browser_dirs(browser):
    return [p for p in _DEFAULT_BROWSER_DIRS.get(browser, ()) if p]


def flatpak_browser_dirs(browser):
    return [p for p in _FLATPAK_BROWSER_DIRS.get(browser, ()) if p]


def detect_flatpak_profile(browser):
    """Если обычный каталог браузера не найден, взять известный путь Flatpak."""
    for path in default_browser_dirs(browser):
        if _dir_exists(path):
            return None
    for path in flatpak_browser_dirs(browser):
        if _dir_exists(path):
            return path
    return None


def resolve_browser_profile(browser, profile=None):
    """Путь профиля для yt-dlp или None (искать в каталоге браузера по умолчанию).

    Пользовательский путь раскрывает ~. Если путь не задан и обычный каталог
    отсутствует, подставляется Flatpak-каталог, когда он есть.
    """
    browser = normalize_browser(browser)
    custom = expand_user_path(profile)
    if custom is not None:
        if not custom.exists():
            raise CookieError(f"каталог профиля браузера не найден: {custom}")
        if not custom.is_dir():
            raise CookieError(f"путь профиля браузера должен быть папкой: {custom}")
        return custom
    return detect_flatpak_profile(browser)


def ytdlp_browser_spec(browser, profile=None):
    """Строка для yt-dlp --cookies-from-browser: chrome или chrome:/путь."""
    browser = normalize_browser(browser)
    resolved = resolve_browser_profile(browser, profile)
    if resolved is None:
        return browser
    return f"{browser}:{resolved}"


def _netscape_data_lines(text):
    lines = []
    for raw in text.splitlines():
        line = raw.strip("\n")
        if not line.strip():
            continue
        if line.startswith("#") and not line.startswith("#HttpOnly_"):
            continue
        lines.append(line[len("#HttpOnly_"):] if line.startswith("#HttpOnly_") else line)
    return lines


def looks_like_netscape(text):
    """Файл похож на cookies.txt: заголовок Netscape или строки из 7 полей через TAB."""
    if not text or not text.strip():
        return False
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    headed = first.startswith("# Netscape HTTP Cookie File") or first.startswith("# HTTP Cookie File")
    rows = _netscape_data_lines(text)
    tab_rows = sum(1 for row in rows[:50] if len(row.split("\t")) >= 7)
    if headed:
        return True
    return tab_rows > 0


def validate_cookies_file(path):
    """Проверить, что файл существует и похож на Netscape cookies.txt. Вернуть Path."""
    cookie_path = expand_user_path(path)
    if cookie_path is None:
        raise CookieError("не указан файл cookies")
    if not cookie_path.exists():
        raise CookieError(f"файл cookies не найден: {cookie_path}")
    if not cookie_path.is_file():
        raise CookieError(f"путь cookies должен быть файлом: {cookie_path}")
    try:
        text = cookie_path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise CookieError(f"не удалось прочитать файл cookies {cookie_path}: {e}") from e
    if not looks_like_netscape(text):
        raise CookieError(
            f"файл {cookie_path} не похож на cookies.txt в формате Netscape. "
            "Нужен экспорт из браузера: первая строка «# Netscape HTTP Cookie File» "
            "или «# HTTP Cookie File», дальше строки из 7 полей через табуляцию.")
    return cookie_path


def prepare_cookies_file(path):
    """Проверить файл. Если заголовка Netscape нет, сохранить копию с заголовком в каталог настроек."""
    cookie_path = validate_cookies_file(path)
    text = cookie_path.read_text(encoding="utf-8", errors="replace")
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if first.startswith("# Netscape HTTP Cookie File") or first.startswith("# HTTP Cookie File"):
        return cookie_path
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    headed = CONFIG_DIR / "cookies-headed.txt"
    headed.write_text("# Netscape HTTP Cookie File\n" + text.lstrip("\n"), encoding="utf-8")
    os.chmod(headed, 0o600)
    return headed


def save_pasted_cookies(text, dest=None):
    """Сохранить вставленный текст cookies.txt в каталог настроек GUI."""
    dest = Path(dest) if dest else PASTED_COOKIES_F
    body = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not looks_like_netscape(body):
        raise CookieError(
            "вставленный текст не похож на cookies.txt в формате Netscape. "
            "Скопируйте содержимое файла, который сохраняет расширение браузера.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not body.lstrip().startswith("# Netscape HTTP Cookie File") and not body.lstrip().startswith("# HTTP Cookie File"):
        body = "# Netscape HTTP Cookie File\n" + body.lstrip("\n")
    dest.write_text(body if body.endswith("\n") else body + "\n", encoding="utf-8")
    os.chmod(dest, 0o600)
    return dest


class Cookies:
    """Источник cookies: файл пользователя важнее браузера."""

    def __init__(self, browser="chrome", profile=None, cookie_file=None):
        self.browser = normalize_browser(browser)
        self.profile = profile
        self.cookie_file = cookie_file
        self.lock = threading.Lock()
        self.refreshed = False
        self.failed = False
        self._resolved_profile = None
        self._profile_resolved = False
        self._user_file = None
        if self.uses_file:
            self.user_cookie_file()
        else:
            self.resolved_profile()

    @property
    def uses_file(self):
        return bool(self.cookie_file)

    def user_cookie_file(self):
        if self._user_file is None and self.cookie_file:
            self._user_file = prepare_cookies_file(self.cookie_file)
        return self._user_file

    def resolved_profile(self):
        if not self._profile_resolved:
            self._resolved_profile = resolve_browser_profile(self.browser, self.profile)
            self._profile_resolved = True
            if self.profile:
                say(f"[3/3 yt-dlp] cookies из {self.browser}, профиль: {self._resolved_profile}")
            elif self._resolved_profile is not None:
                say(f"[3/3 yt-dlp] обычный каталог {self.browser} не найден, беру Flatpak: {self._resolved_profile}")
        return self._resolved_profile

    def browser_spec(self):
        profile = self.resolved_profile()
        if profile is None:
            return self.browser
        return f"{self.browser}:{profile}"

    def _cache_matches(self):
        meta = jload(COOKIES_META_F, {})
        profile = self.resolved_profile()
        return (meta.get("browser") == self.browser
                and (meta.get("profile") or None) == (str(profile) if profile else None))

    def _write_meta(self):
        profile = self.resolved_profile()
        jsave(COOKIES_META_F, {
            "browser": self.browser,
            "profile": str(profile) if profile else None,
            "ts": time.time(),
        })

    def ensure(self, force=False):
        if self.uses_file:
            with self.lock:
                return self.user_cookie_file()
        with self.lock:
            profile = self.resolved_profile()
            fresh = (COOKIES_F.exists()
                     and time.time() - COOKIES_F.stat().st_mtime < COOKIE_MAX_AGE
                     and self._cache_matches())
            if fresh and not force:
                return COOKIES_F
            if force and self.refreshed:
                return COOKIES_F if COOKIES_F.exists() else None
            if self.failed and not force:
                return COOKIES_F if COOKIES_F.exists() and self._cache_matches() else None
            t = time.time()
            try:
                from yt_dlp.cookies import extract_cookies_from_browser
                from http.cookiejar import MozillaCookieJar
                jar = extract_cookies_from_browser(self.browser, str(profile) if profile else None)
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
                self._write_meta()
                if force:
                    self.refreshed = True
                say(f"[3/3 yt-dlp] cookies {self.browser} экспортированы ({n} шт., {time.time() - t:.1f} с)")
            except Exception as e:
                self.failed = True
                say(f"[3/3 yt-dlp] не удалось экспортировать cookies {self.browser}: {type(e).__name__}: {str(e)[:150]}")
            return COOKIES_F if COOKIES_F.exists() and self._cache_matches() else None
