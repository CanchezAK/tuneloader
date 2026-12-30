# -*- coding: utf-8 -*-
"""spotdl-gui — лёгкий Qt5-интерфейс для spotdl-get (системный python3 + python3-pyqt5)."""
import os, re, sys, json, signal, shutil
from pathlib import Path
from PyQt5.QtCore import QProcess, QTimer, Qt, QProcessEnvironment
from PyQt5.QtGui import QFont, QTextCursor
from PyQt5.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
                             QPlainTextEdit, QLineEdit, QPushButton, QComboBox, QCheckBox, QSpinBox,
                             QProgressBar, QFileDialog, QMessageBox, QDialog, QDialogButtonBox)

HOME = Path.home()
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
SETTINGS = CONFIG_HOME / "spotdl-get" / "gui.json"
_here = Path(__file__).resolve().parent.parent / "bin" / "spotdl-get"   # рядом в venv/bin
CLI = str(_here) if _here.exists() else (shutil.which("spotdl-get") or str(HOME / ".local" / "bin" / "spotdl-get"))
PROG_RX = re.compile(r"\[прогресс\] (\d+)/(\d+)")


def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(d):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


class Win(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("spotdl-get — загрузка из Spotify")
        self.resize(900, 760)
        s = load_settings()
        self.proc = None
        self.mode = None

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Ссылки Spotify (трек / альбом / плейлист / spotify:… / spotify.link / текст), по одной в строке:"))
        self.urls = QPlainTextEdit()
        self.urls.setPlaceholderText("https://open.spotify.com/track/…")
        self.urls.setMaximumHeight(120)
        lay.addWidget(self.urls)

        g = QGridLayout()
        g.addWidget(QLabel("Папка:"), 0, 0)
        self.dir = QLineEdit(s.get("dir") or str(HOME / "Music"))
        g.addWidget(self.dir, 0, 1, 1, 4)
        b = QPushButton("Выбрать…")
        b.clicked.connect(self.pick_dir)
        g.addWidget(b, 0, 5)

        g.addWidget(QLabel("Формат:"), 1, 0)
        self.fmt = QComboBox()
        self.fmt.addItems(["mp3", "opus", "flac", "m4a"])
        self.fmt.setCurrentText(s.get("format", "mp3"))
        g.addWidget(self.fmt, 1, 1)
        g.addWidget(QLabel("Битрейт:"), 1, 2)
        self.br = QComboBox()
        self.br.addItems(["по умолчанию", "128k", "192k", "256k", "320k"])
        self.br.setCurrentText(s.get("bitrate", "по умолчанию"))
        g.addWidget(self.br, 1, 3)
        g.addWidget(QLabel("Потоков:"), 1, 4)
        self.thr = QSpinBox()
        self.thr.setRange(1, 8)
        self.thr.setValue(int(s.get("threads", 3)))
        g.addWidget(self.thr, 1, 5)
        self.refresh = QCheckBox("Обновить данные Spotify (--refresh)")
        g.addWidget(self.refresh, 2, 0, 1, 3)
        self.nom3u = QCheckBox("Без .m3u8")
        self.nom3u.setChecked(bool(s.get("no_m3u", False)))
        g.addWidget(self.nom3u, 2, 3, 1, 3)

        g.addWidget(QLabel("Браузер:"), 3, 0)
        self.browser = QComboBox()
        self.browser.addItems(["chrome", "chromium", "firefox", "brave", "edge", "vivaldi", "opera"])
        self.browser.setCurrentText(s.get("browser", "chrome"))
        g.addWidget(self.browser, 3, 1)
        lay.addLayout(g)

        g2 = QGridLayout()
        g2.addWidget(QLabel("Профиль:"), 0, 0)
        self.profile = QLineEdit(s.get("browser_profile") or "")
        self.profile.setPlaceholderText("необязательно, напр. ~/.var/app/com.google.Chrome/config/google-chrome")
        g2.addWidget(self.profile, 0, 1)
        pb = QPushButton("Выбрать…")
        pb.clicked.connect(self.pick_profile)
        g2.addWidget(pb, 0, 2)

        g2.addWidget(QLabel("Cookies:"), 1, 0)
        self.cookies = QLineEdit(s.get("cookies") or "")
        self.cookies.setPlaceholderText("необязательно: файл cookies.txt (важнее браузера)")
        g2.addWidget(self.cookies, 1, 1)
        cookie_btns = QHBoxLayout()
        cb = QPushButton("Add cookies file")
        cb.clicked.connect(self.pick_cookies)
        paste_b = QPushButton("Вставить…")
        paste_b.clicked.connect(self.paste_cookies)
        cookie_btns.addWidget(cb)
        cookie_btns.addWidget(paste_b)
        g2.addLayout(cookie_btns, 1, 2)
        hint = QLabel("Если указаны и файл cookies, и браузер, используется файл. "
                      "Для Chrome из Flatpak укажите папку профиля или оставьте поле пустым — путь будет найден сам.")
        hint.setWordWrap(True)
        g2.addWidget(hint, 2, 0, 1, 3)
        lay.addLayout(g2)

        h = QHBoxLayout()
        self.start_b = QPushButton("▶ Скачать")
        self.stop_b = QPushButton("■ Стоп")
        self.upd_b = QPushButton("⟳ Обновить yt-dlp")
        self.open_b = QPushButton("Открыть папку")
        self.stop_b.setEnabled(False)
        self.start_b.clicked.connect(self.start)
        self.stop_b.clicked.connect(self.stop)
        self.upd_b.clicked.connect(self.update_ytdlp)
        self.open_b.clicked.connect(self.open_dir)
        for w in (self.start_b, self.stop_b, self.upd_b, self.open_b):
            h.addWidget(w)
        lay.addLayout(h)

        self.bar = QProgressBar()
        self.bar.setFormat("%v / %m")
        self.bar.setValue(0)
        lay.addWidget(self.bar)
        self.status = QLabel("Готов.")
        lay.addWidget(self.status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("Monospace", 9))
        self.log.setMaximumBlockCount(5000)
        lay.addWidget(self.log, 1)
        self._buf = ""

    # ---------------------------------------------------------------- helpers
    def pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Папка для музыки", self.dir.text())
        if d:
            self.dir.setText(d)

    def pick_profile(self):
        start = self.profile.text().strip() or str(HOME / ".var" / "app")
        if start.startswith("~"):
            start = os.path.expanduser(start)
        d = QFileDialog.getExistingDirectory(self, "Папка профиля браузера", start)
        if d:
            self.profile.setText(d)

    def pick_cookies(self):
        start = self.cookies.text().strip() or str(HOME)
        if start.startswith("~"):
            start = os.path.expanduser(start)
        path, _ = QFileDialog.getOpenFileName(self, "Add cookies file", start, "cookies.txt (*.txt);;Все файлы (*)")
        if path:
            self.cookies.setText(path)

    def paste_cookies(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Вставить cookies.txt")
        dlg.resize(640, 360)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("Вставьте содержимое cookies.txt (формат Netscape) и нажмите «Сохранить»."))
        edit = QPlainTextEdit()
        v.addWidget(edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        v.addWidget(buttons)
        if dlg.exec_() != QDialog.Accepted:
            return
        try:
            from spotdl_get.cookies import save_pasted_cookies, CookieError
        except ImportError:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from spotdl_get.cookies import save_pasted_cookies, CookieError
        try:
            saved = save_pasted_cookies(edit.toPlainText())
        except CookieError as e:
            QMessageBox.warning(self, "spotdl-get", str(e))
            return
        except Exception as e:
            QMessageBox.warning(self, "spotdl-get", f"не удалось сохранить cookies: {e}")
            return
        self.cookies.setText(str(saved))
        QMessageBox.information(self, "spotdl-get", f"Cookies сохранены в {saved}")

    def open_dir(self):
        QProcess.startDetached("xdg-open", [self.dir.text()])

    def append(self, text):
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText(text)
        self.log.moveCursor(QTextCursor.End)

    def busy(self, on):
        self.start_b.setEnabled(not on)
        self.upd_b.setEnabled(not on)
        self.stop_b.setEnabled(on)

    def _run(self, args, mode):
        self.proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1")
        env.insert("PATH", str(Path(CLI).parent) + ":" + str(HOME / ".local" / "bin") + ":" + env.value("PATH"))
        self.proc.setProcessEnvironment(env)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self.on_out)
        self.proc.finished.connect(self.on_done)
        self.mode = mode
        self.busy(True)
        # setsid: своя группа процессов, чтобы «Стоп» гасил и yt-dlp/ffmpeg
        self.proc.start("setsid", [CLI] + args)

    def start(self):
        urls = [u.strip() for u in self.urls.toPlainText().splitlines() if u.strip()]
        if not urls:
            QMessageBox.information(self, "spotdl-get", "Вставьте хотя бы одну ссылку.")
            return
        cookies_path = self.cookies.text().strip()
        profile_path = self.profile.text().strip()
        if cookies_path:
            try:
                from spotdl_get.cookies import validate_cookies_file, CookieError
            except ImportError:
                sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
                from spotdl_get.cookies import validate_cookies_file, CookieError
            try:
                validate_cookies_file(cookies_path)
            except CookieError as e:
                QMessageBox.warning(self, "spotdl-get", str(e))
                return
        elif profile_path:
            expanded = os.path.expanduser(profile_path)
            if not os.path.isdir(expanded):
                QMessageBox.warning(self, "spotdl-get", f"Папка профиля браузера не найдена:\n{expanded}")
                return
        args = urls + ["--dir", self.dir.text(), "--format", self.fmt.currentText(), "--threads", str(self.thr.value()),
                       "--cookies-from-browser", self.browser.currentText()]
        if self.br.currentText() != "по умолчанию":
            args += ["--bitrate", self.br.currentText()]
        if self.refresh.isChecked():
            args.append("--refresh")
        if self.nom3u.isChecked():
            args.append("--no-m3u")
        if cookies_path:
            args += ["--cookies", cookies_path]
        elif profile_path:
            args += ["--browser-profile", profile_path]
        save_settings({"dir": self.dir.text(), "format": self.fmt.currentText(), "bitrate": self.br.currentText(),
                       "threads": self.thr.value(), "no_m3u": self.nom3u.isChecked(),
                       "browser": self.browser.currentText(), "browser_profile": profile_path,
                       "cookies": cookies_path})
        self.log.clear()
        self.bar.setMaximum(max(1, len(urls)))
        self.bar.setValue(0)
        self.status.setText("Скачиваю…")
        self._run(args, "download")

    def update_ytdlp(self):
        self.log.clear()
        self.status.setText("Обновляю yt-dlp…")
        self.bar.setMaximum(0)
        self._run(["--update"], "update")

    def stop(self):
        if self.proc and self.proc.state() != QProcess.NotRunning:
            pid = int(self.proc.processId())
            try:
                os.killpg(pid, signal.SIGTERM)
            except Exception:
                self.proc.terminate()
            QTimer.singleShot(3000, self._kill)
            self.status.setText("Останавливаю…")

    def _kill(self):
        if self.proc and self.proc.state() != QProcess.NotRunning:
            try:
                os.killpg(int(self.proc.processId()), signal.SIGKILL)
            except Exception:
                self.proc.kill()

    def on_out(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self.append(data)
        self._buf = (self._buf + data)[-2000:]
        for m in PROG_RX.finditer(data):
            a, b = int(m.group(1)), int(m.group(2))
            self.bar.setMaximum(b)
            self.bar.setValue(a)
        line = [l for l in data.splitlines() if l.strip()]
        if line:
            self.status.setText(line[-1][:140])

    def on_done(self, code, _status):
        self.busy(False)
        if self.bar.maximum() == 0:
            self.bar.setMaximum(1)
            self.bar.setValue(1)
        if self.mode == "download":
            self.status.setText("Готово ✔" if code == 0 else f"Завершено с ошибками (код {code}) — см. журнал")
        else:
            self.status.setText("yt-dlp обновлён ✔" if code == 0 else f"Обновление не удалось (код {code})")
        print(f"GUI_DONE mode={self.mode} code={code}", flush=True)
        if os.environ.get("SPOTDL_GUI_SELFTEST"):
            QApplication.instance().quit()

    def closeEvent(self, e):
        save_settings({"dir": self.dir.text(), "format": self.fmt.currentText(), "bitrate": self.br.currentText(),
                       "threads": self.thr.value(), "no_m3u": self.nom3u.isChecked(),
                       "browser": self.browser.currentText(), "browser_profile": self.profile.text().strip(),
                       "cookies": self.cookies.text().strip()})
        if self.proc and self.proc.state() != QProcess.NotRunning:
            if QMessageBox.question(self, "spotdl-get", "Загрузка идёт. Остановить и выйти?") != QMessageBox.Yes:
                e.ignore()
                return
            self.stop()
            self._kill()
        e.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("spotdl-get")
    w = Win()
    w.show()
    st = os.environ.get("SPOTDL_GUI_SELFTEST")
    if st:
        # самопроверка: SPOTDL_GUI_SELFTEST='ссылка|папка|формат' — запустить загрузку и выйти по окончании
        url, d, fmt = (st.split("|") + ["", "", ""])[:3]
        w.urls.setPlainText(url)
        if d:
            w.dir.setText(d)
        if fmt:
            w.fmt.setCurrentText(fmt)
        QTimer.singleShot(200, w.start)
        QTimer.singleShot(300000, app.quit)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
