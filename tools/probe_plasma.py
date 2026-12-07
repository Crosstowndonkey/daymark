"""Run in KDE to exercise real notifications with disposable task data."""
import os
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from daymark.desktop import APP_ID, DEFAULTS
from daymark.store import Store
from daymark.window import Window


def main() -> int:
    os.umask(0o077)
    app = QApplication([])
    app.setApplicationName("Daymark")
    app.setDesktopFileName(APP_ID)
    with TemporaryDirectory(prefix="daymark-plasma-check-") as folder:
        path = Path(folder) / "probe.sqlite3"
        store = Store(path)
        ident = store.save(dict(title="Daymark desktop verification", due=date.today().isoformat(),
                                time="00:00", reminder=True))
        window = Window(store, DEFAULTS | dict(backup_days=0))
        print("Qt platform:", app.platformName(), flush=True)
        print("Tray available:", QSystemTrayIcon.isSystemTrayAvailable(), flush=True)
        print("Tray registered:", window.tray.isVisible(), flush=True)

        def poll() -> None:
            task = window.task(ident)
            if task["notified"] or task["snooze"]:
                print("Plasma acknowledged notification; fallback Snooze available:", not window.snooze_button.isHidden(), flush=True)
                app.exit(0 if app.platformName() == "wayland" and window.tray.isVisible() else 3)
        observation = QTimer(interval=100)
        observation.timeout.connect(poll)
        observation.start()
        QTimer.singleShot(17000, lambda: app.exit(2))
        result = app.exec()
        if result == 2:
            print("No desktop notification acknowledgement received.", flush=True)
        observation.stop()
        window.tray.hide()
        store.db.close()
        return result


if __name__ == "__main__":
    sys.exit(main())
