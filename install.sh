#!/usr/bin/env bash
# tuneloader (команды spotdl-get / spotdl-gui) — установка одной командой, без sudo.
#   ./install.sh              установить или обновить
#   ./install.sh --no-gui     без графического интерфейса
#   ./install.sh --uninstall  удалить программу (кэш и скачанная музыка не трогаются)
#   ./install.sh --uninstall --purge   удалить ещё и кэш (~/.cache/spotdl-get)
set -euo pipefail

APP=tuneloader
REPO="$(cd "$(dirname "$0")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
PREFIX="${TUNELOADER_HOME:-$DATA_HOME/$APP}"
BIN_DIR="${TUNELOADER_BIN:-$HOME/.local/bin}"
APPS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
CACHE_DIR="${SPOTDL_GET_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/spotdl-get}"
VENV="$PREFIX/venv"
TOOLS="$PREFIX/bin"
WITH_GUI=1
PURGE=0
ACTION=install

for a in "$@"; do
  case "$a" in
    --uninstall) ACTION=uninstall ;;
    --purge) PURGE=1 ;;
    --no-gui) WITH_GUI=0 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "Неизвестный параметр: $a" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "$*"; }
warn() { printf 'ВНИМАНИЕ: %s\n' "$*" >&2; }
die() { printf 'ОШИБКА: %s\n' "$*" >&2; exit 1; }

if [ "$ACTION" = uninstall ]; then
  for c in spotdl-get spotdl-gui; do
    f="$BIN_DIR/$c"
    if [ -L "$f" ] && readlink "$f" | grep -q "$PREFIX/"; then rm -f "$f"; fi
  done
  rm -f "$APPS_DIR/spotdl-get.desktop" "$ICON_DIR/spotdl-get.svg"
  rm -rf "$PREFIX"
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" 2>/dev/null || true
  if [ "$PURGE" = 1 ]; then rm -rf "$CACHE_DIR"; say "Кэш удалён: $CACHE_DIR"; fi
  say "tuneloader удалён ($PREFIX). Скачанная музыка не тронута."
  [ "$PURGE" = 1 ] || say "Кэш остался в $CACHE_DIR (удалить вместе с программой: --uninstall --purge)."
  exit 0
fi

# ---------------------------------------------------------------- python
PY="$(command -v python3 || true)"
[ -n "$PY" ] || die "не найден python3. Установите Python 3.11 или новее."
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || die "нужен Python 3.11 или новее, найден: $("$PY" -V 2>&1)"
PYTAG="$("$PY" -c 'import sys; print(f"cp{sys.version_info[0]}{sys.version_info[1]}")')"
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) ARCH=x86_64 ;;
  aarch64|arm64) ARCH=aarch64 ;;
esac
say "== tuneloader: установка в $PREFIX (Python $("$PY" -c 'import sys; print(sys.version.split()[0])'), $ARCH)"

mkdir -p "$PREFIX" "$TOOLS" "$BIN_DIR"

# ---------------------------------------------------------------- venv
if [ ! -x "$VENV/bin/python" ]; then
  rm -rf "$VENV"
  "$PY" -m venv "$VENV" >/dev/null 2>&1 || "$PY" -m venv --without-pip "$VENV" >/dev/null 2>&1 || {
    rm -rf "$VENV"
    die "не удалось создать виртуальное окружение (модуль venv)."
  }
fi
VPY="$VENV/bin/python"
if ! "$VPY" -m pip --version >/dev/null 2>&1; then
  say "-- pip в системе нет (ensurepip отсутствует) — ставлю pip из репозитория"
  PIPWHL="$(ls "$REPO"/vendor/pip/pip-*.whl | head -1)"
  "$VPY" - "$PIPWHL" <<'PYEOF'
import sys, sysconfig, zipfile
zipfile.ZipFile(sys.argv[1]).extractall(sysconfig.get_paths()["purelib"])
PYEOF
  "$VPY" -m pip --version >/dev/null 2>&1 || die "не удалось установить pip из vendor/pip"
fi

# ---------------------------------------------------------------- python packages (из vendor/)
say "-- ставлю Python-пакеты из vendor/wheels (без интернета)"
REQ="$PREFIX/.requirements.txt"
cat > "$REQ" <<'EOF'
spotdl==4.6.0
spotapi==1.2.8
spotipyfree==1.9.15
spotipy==2.26.0
yt-dlp==2026.12.12
yt-dlp-ejs==0.9.0
ytmusicapi==1.12.4
mutagen==1.48.1
requests==2.34.2
soundcloud-v2==1.7.0
beautifulsoup4==4.15.0
platformdirs==4.15.1
pydantic==2.14.4
python-slugify==8.0.4
rapidfuzz==3.14.7
rich==13.9.4
syncedlyrics==1.0.1
curl-cffi==0.15.0
EOF
"$VPY" -m pip install -q --disable-pip-version-check --no-index --find-links "$REPO/vendor/wheels" --only-binary=:all: --ignore-requires-python -r "$REQ" \
  || die "не удалось поставить пакеты из vendor/wheels. Возможно, нет сборки под $PYTAG / $ARCH (поддерживаются CPython 3.11–3.15, x86_64 и aarch64, glibc)."
SITE="$("$VPY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
rm -rf "$SITE/spotdl_get"
cp -r "$REPO/src/spotdl_get" "$SITE/spotdl_get"
find "$SITE/spotdl_get" -name __pycache__ -prune -exec rm -rf {} +
"$VPY" -c 'import spotdl, spotapi, spotapi._hashcache, spotapi.tunables, yt_dlp, mutagen, curl_cffi, rapidfuzz, spotdl_get.cli' \
  || die "проверка импорта не прошла"

fetch() { # url dest sha256
  local url="$1" dest="$2" sha="$3" tmp="$2.part"
  if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 3 -o "$tmp" "$url" || return 1
  elif command -v wget >/dev/null 2>&1; then wget -q -O "$tmp" "$url" || return 1
  else "$VPY" - "$url" "$tmp" <<'PYEOF' || return 1
import sys, urllib.request, shutil
with urllib.request.urlopen(sys.argv[1], timeout=60) as r, open(sys.argv[2], "wb") as f:
    shutil.copyfileobj(r, f)
PYEOF
  fi
  local got
  got="$("$VPY" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$tmp")"
  if [ "$got" != "$sha" ]; then rm -f "$tmp"; warn "контрольная сумма не совпала: $url"; return 1; fi
  mv -f "$tmp" "$dest"
}

# ---------------------------------------------------------------- ffmpeg
if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then
  say "-- ffmpeg: системный ($(command -v ffmpeg))"
elif [ -x "$TOOLS/ffmpeg" ] && [ -x "$TOOLS/ffprobe" ]; then
  say "-- ffmpeg: уже установлен в $TOOLS"
else
  FFURL=""
  case "$ARCH" in
    x86_64)  FFURL=https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz
             FFSHA=abda8d77ce8309141f83ab8edf0596834087c52467f6badf376a6a2a4c87cf67 ;;
    aarch64) FFURL=https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-arm64-static.tar.xz
             FFSHA=f4149bb2b0784e30e99bdda85471c9b5930d3402014e934a5098b41d0f7201b1 ;;
  esac
  if [ -n "$FFURL" ]; then
    say "-- ffmpeg не найден — скачиваю статическую сборку (~42 МБ)"
    if fetch "$FFURL" "$PREFIX/ffmpeg.tar.xz" "$FFSHA"; then
      rm -rf "$PREFIX/.ffx"; mkdir -p "$PREFIX/.ffx"
      "$VPY" -c 'import tarfile,sys; tarfile.open(sys.argv[1]).extractall(sys.argv[2])' "$PREFIX/ffmpeg.tar.xz" "$PREFIX/.ffx"
      cp "$PREFIX"/.ffx/*/ffmpeg "$PREFIX"/.ffx/*/ffprobe "$TOOLS/"
      chmod +x "$TOOLS/ffmpeg" "$TOOLS/ffprobe"
      rm -rf "$PREFIX/.ffx" "$PREFIX/ffmpeg.tar.xz"
      say "   ffmpeg установлен в $TOOLS"
    else
      warn "ffmpeg скачать не удалось — без него конвертация в mp3 не работает. Установите ffmpeg и запустите ./install.sh снова."
    fi
  else
    warn "ffmpeg не найден, готовой сборки для $ARCH нет — установите ffmpeg."
  fi
fi

# ---------------------------------------------------------------- deno
if command -v deno >/dev/null 2>&1; then
  say "-- deno: системный ($(command -v deno))"
elif [ -x "$TOOLS/deno" ]; then
  say "-- deno: уже установлен в $TOOLS"
else
  DURL=""
  case "$ARCH" in
    x86_64)  DURL=https://github.com/denoland/deno/releases/download/v2.9.9/deno-x86_64-unknown-linux-gnu.zip
             DSHA=96d071a7efe3104f3aab665ea4cfd7be8268a9b0e1ecdb4648b0108da91dd909 ;;
    aarch64) DURL=https://github.com/denoland/deno/releases/download/v2.9.9/deno-aarch64-unknown-linux-gnu.zip
             DSHA=038787cef2029b4c8260abfea17bbfd7b7af2d62e023d4d629d0006848c36df1 ;;
  esac
  if [ -n "$DURL" ]; then
    say "-- deno не найден — скачиваю deno 2.9.9 (~43 МБ)"
    if fetch "$DURL" "$PREFIX/deno.zip" "$DSHA"; then
      "$VPY" -c 'import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extract("deno", sys.argv[2])' "$PREFIX/deno.zip" "$TOOLS"
      chmod +x "$TOOLS/deno"; rm -f "$PREFIX/deno.zip"
      say "   deno установлен в $TOOLS"
    else
      warn "deno скачать не удалось — часть загрузок с YouTube может не работать."
    fi
  fi
fi

# ---------------------------------------------------------------- GUI (PyQt5, необязательно)
GUI_PY=""
if [ "$WITH_GUI" = 1 ]; then
  if "$VPY" -c 'import PyQt5.QtWidgets' >/dev/null 2>&1; then
    GUI_PY="$VPY"
  elif "$PY" -c 'import PyQt5.QtWidgets' >/dev/null 2>&1; then
    GUI_PY="$PY"; say "-- GUI: используется системный PyQt5"
  elif [ "$ARCH" = x86_64 ]; then
    say "-- GUI: скачиваю PyQt5 5.15.11 (~70 МБ)"
    QD="$PREFIX/qt-wheels"; mkdir -p "$QD"
    QOK=1
    fetch https://files.pythonhosted.org/packages/b4/8c/4065950f9d013c4b2e588fe33cf04e564c2322842d84dbcbce5ba1dc28b0/PyQt5-5.15.11-cp38-abi3-manylinux_2_17_x86_64.whl "$QD/PyQt5-5.15.11-cp38-abi3-manylinux_2_17_x86_64.whl" cd672a6738d1ae33ef7d9efa8e6cb0a1525ecf53ec86da80a9e1b6ec38c8d0f1 || QOK=0
    fetch https://files.pythonhosted.org/packages/de/a0/dd9889ed9bf100d6d8b9d608b2689dc2a7f871f9489a0c563a8cf78c329f/pyqt5_qt5-5.15.19-py3-none-manylinux2014_x86_64.whl "$QD/pyqt5_qt5-5.15.19-py3-none-manylinux2014_x86_64.whl" 31421d9c31fb29a8faee4b8b3c32658fb51a9e8c4c708075121162fa44faf80e || QOK=0
    SIP=""; SIPU=""
    case "$PYTAG" in
      cp311) SIP=36212154c64f91c4d1584ea1792e5e71a7502f53a10a3b52659f660243e461eb; SIPU=https://files.pythonhosted.org/packages/b5/e0/e4778da58166e77f2cbb86d756a72a28dbd399b86e33725986826d2b9261/pyqt5_sip-12.20.1-cp311-cp311-manylinux_2_5_x86_64.manylinux1_x86_64.whl ;;
      cp312) SIP=b3df856ad5cb8399c52997ec67074e0295d7bcd2b35199fa0e6387f7c609e08a; SIPU=https://files.pythonhosted.org/packages/00/57/1e3d1c73662fb67ac50c02aa42d27600ce9adcd13a036e4283a705db8f6d/pyqt5_sip-12.20.1-cp312-cp312-manylinux_2_5_x86_64.manylinux1_x86_64.whl ;;
      cp313) SIP=f0a9f1eeae6ffe25f29b4e58bbd0cd77dfadbcc08de0fdab74f2f089c51a05b1; SIPU=https://files.pythonhosted.org/packages/02/d4/5b7d5ce8577faf7811209494cbae43ed0844a69cc9b8ff7562c24cab15d0/pyqt5_sip-12.20.1-cp313-cp313-manylinux_2_5_x86_64.manylinux1_x86_64.whl ;;
      cp314) SIP=d815b444fba57024a5f051905286c048792ded4edc89ea5de40a8c5f2f8fcd21; SIPU=https://files.pythonhosted.org/packages/87/6e/caea55c1039d5189c43d03799a3fd781f9959d8e540363bdada64c1f82db/pyqt5_sip-12.20.1-cp314-cp314-manylinux_2_5_x86_64.manylinux1_x86_64.whl ;;
      cp315) SIP=462040f2d3450d3fc6ebd4e30cdaee7e30db8bb02544f367d9120437fb77d025; SIPU=https://files.pythonhosted.org/packages/80/21/44ddd086ce2b8aa6026440ec194116083d6fafc93f59ceb574905c7bbe6d/pyqt5_sip-12.20.1-cp315-cp315-manylinux_2_5_x86_64.manylinux1_x86_64.whl ;;
      *) QOK=0 ;;
    esac
    if [ -n "$SIPU" ]; then
      fetch "$SIPU" "$QD/pyqt5_sip-12.20.1-$PYTAG-$PYTAG-manylinux_2_5_x86_64.manylinux1_x86_64.whl" "$SIP" || QOK=0
    fi
    if [ "$QOK" = 1 ] && "$VPY" -m pip install -q --disable-pip-version-check --no-index --find-links "$QD" PyQt5==5.15.11 PyQt5-Qt5==5.15.19 PyQt5-sip==12.20.1; then
      GUI_PY="$VPY"; rm -rf "$QD"
    else
      warn "PyQt5 поставить не удалось — GUI недоступен, консольная команда spotdl-get работает."
    fi
  else
    warn "для $ARCH нет готовых колёс PyQt5 на PyPI — GUI будет работать, если установлен системный python3-pyqt5."
  fi
  if [ -n "$GUI_PY" ] && ! QT_QPA_PLATFORM=offscreen "$GUI_PY" -c 'import PyQt5.QtWidgets' >/dev/null 2>&1; then
    warn "PyQt5 установлен, но не загружается (обычно не хватает системных библиотек libGL/libEGL/libxkbcommon/libdbus). GUI может не запуститься."
  fi
fi

# ---------------------------------------------------------------- launchers
cat > "$VENV/bin/spotdl-get" <<EOF
#!$VPY
import sys
from spotdl_get.cli import run
run()
EOF
chmod +x "$VENV/bin/spotdl-get"
rm -f "$VENV/bin/spotdl-gui"
if [ -n "$GUI_PY" ]; then
  if [ "$GUI_PY" = "$VPY" ]; then
    cat > "$VENV/bin/spotdl-gui" <<EOF
#!$VPY
import sys
from spotdl_get.gui import main
main()
EOF
  else
    cat > "$VENV/bin/spotdl-gui" <<EOF
#!$GUI_PY
import sys
sys.path.insert(0, "$SITE")
from spotdl_get.gui import main
main()
EOF
  fi
  chmod +x "$VENV/bin/spotdl-gui"
fi

for c in spotdl-get spotdl-gui; do
  f="$BIN_DIR/$c"
  if [ -e "$f" ] && [ ! -L "$f" ]; then mv "$f" "$f.pre-tuneloader.bak"; say "-- старый $f сохранён как $f.pre-tuneloader.bak"; fi
done
ln -sfn "$VENV/bin/spotdl-get" "$BIN_DIR/spotdl-get"
if [ -n "$GUI_PY" ]; then ln -sfn "$VENV/bin/spotdl-gui" "$BIN_DIR/spotdl-gui"; else rm -f "$BIN_DIR/spotdl-gui"; fi

if [ -n "$GUI_PY" ]; then
  mkdir -p "$APPS_DIR" "$ICON_DIR"
  cp "$REPO/share/spotdl-get.svg" "$ICON_DIR/spotdl-get.svg"
  sed "s|^Exec=.*|Exec=$BIN_DIR/spotdl-gui|" "$REPO/share/spotdl-get.desktop" > "$APPS_DIR/spotdl-get.desktop"
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" 2>/dev/null || true
fi
printf '%s\n' "$REPO" > "$PREFIX/source-path"

say ""
say "== Готово. Команда: spotdl-get <ссылка Spotify>$([ -n "$GUI_PY" ] && echo '   |   окно: spotdl-gui')"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) say "   $BIN_DIR нет в PATH. Добавьте: export PATH=\"\$HOME/.local/bin:\$PATH\""
     say "   или запускайте по полному пути: $BIN_DIR/spotdl-get" ;;
esac
PATH="$TOOLS:$PATH" "$VENV/bin/spotdl-get" --version || true
