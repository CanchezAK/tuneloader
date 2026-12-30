# tuneloader

Надёжная загрузка музыки по ссылкам из Spotify: трек, альбом, плейлист или просто текст.
Команды: `spotdl-get` (консоль) и `spotdl-gui` (окно на Qt5, без браузера).

Каждая ссылка проходит 3 этапа, и результат каждого этапа сохраняется в кэш.
Если упал один этап, остальные заново не запускаются: Spotify повторно не опрашивается, найденная ссылка на YouTube не теряется.

## Установка

Нужны только `git` и `python3` версии 3.11 или новее. Права root и пакетный менеджер не нужны.

```bash
git clone https://github.com/CanchezAK/tuneloader.git
cd tuneloader
./install.sh
```

Установщик:
- создаёт своё окружение в `~/.local/share/tuneloader/venv` (если в системе нет pip/ensurepip, pip ставится из `vendor/pip`);
- ставит все Python-пакеты из `vendor/wheels` — без интернета и без PyPI;
- если в системе нет `ffmpeg`/`ffprobe` или `deno`, скачивает готовые сборки (x86_64 и aarch64) и проверяет их SHA-256;
- ставит PyQt5 для окна: берёт уже установленный, иначе скачивает колёса PyQt5 с PyPI (x86_64) с проверкой SHA-256. Если не вышло, ставится только консольная команда;
- кладёт команды в `~/.local/bin`, пункт меню и иконку — в `~/.local/share/applications` и `~/.local/share/icons`.

Параметры: `./install.sh --no-gui` — без окна; `./install.sh --uninstall` — удалить; `./install.sh --uninstall --purge` — удалить вместе с кэшем.
Обновление: `git pull && ./install.sh`.

Интернет при установке нужен только для ffmpeg, deno и PyQt5, если их нет в системе. Сами Python-пакеты всегда берутся из репозитория.

## Команды

| Команда | Что делает |
|---|---|
| `spotdl-get <ссылка> [ещё…]` | скачать в текущую папку |
| `spotdl-get <ссылка> -d ~/Music` | скачать в указанную папку |
| `spotdl-gui` | окно (Qt5), есть в меню приложений |
| `spotdl-get --update` | обновить yt-dlp и deno внутри окружения tuneloader |
| `spotdl-get --version` | версии программы и компонентов |

Понимает ссылки `https://open.spotify.com/(intl-xx/)track|album|playlist/…?si=…`, `spotify:track:…`, короткие `https://spotify.link/…` и обычный текст: `spotdl-get 'Кино Кукушка'`.

Опции: `--format mp3|opus|m4a|flac`, `--bitrate 192k`, `--threads N`, `-o ШАБЛОН`, `--refresh`, `--no-spotapi`, `--no-m3u`, `--refresh-cookies`, `--cookies-from-browser BROWSER`, `--browser-profile ПАПКА`, `--cookies FILE`, `--reset-strategy`.

Для альбомов и плейлистов по умолчанию: `{list-name}/{list-position} - {artists} - {title}` плюс файл `<название>.m3u8`.

## Cookies: браузер, Flatpak и файл

YouTube иногда просит «войти, чтобы подтвердить, что вы не бот». Тогда программе нужны cookies браузера, в котором вы уже открывали YouTube.

По умолчанию берётся **Chrome** из обычной папки `~/.config/google-chrome`. На Bazzite и других системах с Flatpak Chrome хранит профиль в другом месте, например:

`~/.var/app/com.google.Chrome/config/google-chrome`

Если обычной папки нет, tuneloader сам проверяет типичные пути Flatpak:

| Браузер | Flatpak |
|---|---|
| Chrome | `~/.var/app/com.google.Chrome/config/google-chrome` |
| Chromium | `~/.var/app/org.chromium.Chromium/config/chromium` |
| Firefox | `~/.var/app/org.mozilla.firefox/.mozilla/firefox` |
| Brave | `~/.var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser` |

Можно указать папку вручную (`~` раскрывается):

```bash
spotdl-get --browser-profile ~/.var/app/com.google.Chrome/config/google-chrome 'Кино Кукушка'
spotdl-get --cookies-from-browser firefox --browser-profile ~/.mozilla/firefox 'Кино Кукушка'
```

Другой способ — экспортировать cookies в файл `cookies.txt` (формат Netscape) расширением браузера, например «Get cookies.txt LOCALLY», и передать файл:

```bash
spotdl-get --cookies ~/cookies.txt 'Кино Кукушка'
```

**Если указаны и файл, и браузер, используется файл.** Файл должен существовать и выглядеть как Netscape `cookies.txt` (первая строка `# Netscape HTTP Cookie File` или `# HTTP Cookie File`, дальше поля через табуляцию). Иначе программа остановится с понятной ошибкой.

В окне `spotdl-gui`:
- список **Браузер** и поле **Профиль** с кнопкой «Выбрать…» — папка профиля;
- кнопка **Add cookies file** — выбрать `cookies.txt`;
- кнопка **Вставить…** — вставить текст cookies, программа сохранит его в `~/.config/spotdl-get/cookies.txt`.

Выбранные браузер, папка профиля и файл запоминаются в настройках окна.

## Как это устроено

1. **[1/3 Spotify]** Метаданные через spotapi. Хэши запросов кэшируются на сутки, на запросы стоят таймауты. Если spotapi не отвечает, данные берутся с публичной страницы `open.spotify.com/embed/…`.
2. **[2/3 поиск]** YouTube Music (spotdl), затем `yt-dlp ytsearch`, YouTube (spotdl), SoundCloud. Найденная ссылка сразу пишется в кэш.
3. **[3/3 yt-dlp]** Скачивание. Cookies браузера экспортируются в файл раз в 6 часов (или берётся ваш `cookies.txt`). Удачная стратегия запоминается. Затем ffmpeg, теги Spotify и обложка.

## Что изменено в сторонних пакетах

Исправления внесены прямо в исходники, без подмены функций во время работы. Исходники с правками лежат в `vendor/patched-src/`, собранные из них wheel — в `vendor/wheels/`. Места правок помечены `spotdl-get patch`.

- **spotapi 1.2.8**: ограниченные повторы и таймауты запросов, общий лимит времени попытки; кэш хэшей запросов на диске на 24 часа и повторная загрузка, если хэши устарели.
- **spotdl 4.6.0**: число просмотров берётся из YouTube Music (~1 с) вместо полного запуска yt-dlp на каждый ролик (30–90 с).
- **requests 2.34.2**: если таймаут не задан, используется 20 с (15 с для youtube.com).

## Файлы

- Программа: `~/.local/share/tuneloader/` (`venv/`, `bin/` — скачанные ffmpeg/deno).
- Команды: `~/.local/bin/spotdl-get`, `~/.local/bin/spotdl-gui`.
- Кэш: `~/.cache/spotdl-get/` (`tracks.json`, `lists.json`, `spotapi_hashes.json`, `state.json`, `chrome_cookies.txt` и `cookies_meta.json` с правами 600).
- Настройки окна: `~/.config/spotdl-get/gui.json`. Вставленные cookies: `~/.config/spotdl-get/cookies.txt`. Настройки по умолчанию читаются из `~/.config/spotdl/config.json`, если он есть.

Каталоги учитывают `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_CONFIG_HOME`.

## Если что-то не так

- Ошибки последнего запуска: `./spotdl-failed.log`. Повторный запуск продолжает с места остановки.
- «Sign in to confirm you're not a bot»: откройте YouTube в браузере, затем `spotdl-get --refresh-cookies <ссылка>`. На Flatpak при необходимости укажите `--browser-profile` или `--cookies cookies.txt`.
- YouTube что-то поменял: `spotdl-get --update`.

## Лицензия

Собственный код tuneloader распространяется по лицензии tuneloader (см. `LICENSE`): использовать программу можно там, где доступ к YouTube и/или Spotify фактически ограничен; изменять и дополнять — где угодно. Вклады третьих лиц в основной репозиторий не принимаются, изменённые версии хранятся в своих форках или ветках (см. `CONTRIBUTING.md`).

Сторонние компоненты в `vendor/` (spotdl — MIT, spotapi — GPL-3.0, mutagen — GPL, pykakasi — GPL, yt-dlp — Unlicense и другие) остаются под своими лицензиями, и условия лицензии tuneloader на них не распространяются; их тексты — в `licenses/`. Компоненты под GPL можно использовать и распространять на условиях GPL.

Поскольку в комплект входят компоненты под GPL-3.0, ограничение на использование относится только к собственному коду tuneloader.
Обратите внимание: **spotapi распространяется под GPL-3.0**, mutagen и pykakasi — под GPL. Поэтому распространять комплект целиком нужно с соблюдением GPL-3.0.

Проект не связан со Spotify. Названия Spotify и spotdl принадлежат их владельцам.

---

## English

tuneloader installs the `spotdl-get` CLI and `spotdl-gui` Qt5 window on Linux with one command after `git clone`:

```bash
git clone https://github.com/CanchezAK/tuneloader.git && cd tuneloader && ./install.sh
```

Requirements: git, Python >= 3.11 (CPython 3.11–3.15, x86_64 or aarch64, glibc). No sudo.
Cookies: by default Chrome (`~/.config/google-chrome`). On Flatpak/Bazzite pass `--browser-profile ~/.var/app/com.google.Chrome/config/google-chrome` or let the program detect that path. A Netscape `cookies.txt` can be passed with `--cookies FILE`; the file wins over the browser. The GUI has a browser list, a profile folder picker, **Add cookies file**, and paste.
All Python dependencies, including patched spotdl 4.6.0, spotapi 1.2.8 and requests 2.34.2, are vendored in `vendor/wheels` (patched sources in `vendor/patched-src`).
If missing, the installer downloads static ffmpeg, deno 2.9.9 and (x86_64) PyQt5 wheels at pinned versions with SHA-256 checks; the GUI is optional, the CLI always works.
Uninstall: `./install.sh --uninstall`.

License: tuneloader's own code is under the tuneloader license (see `LICENSE`): use is permitted where access to YouTube and/or Spotify is factually restricted; modification is permitted everywhere; third-party contributions are not accepted upstream. Third-party components in `vendor/` remain under their own licenses, and because GPL-3.0 components are bundled, the use restriction applies only to tuneloader's own code. Redistributing the bundle must comply with GPL-3.0.
