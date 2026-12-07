"""XDG paths, desktop activation and event-driven reminders."""
import json
from html import escape
import logging
import os
import shutil
import subprocess
from datetime import datetime, time, timedelta
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Slot
from PySide6.QtDBus import QDBusConnection

APP_ID = "io.daymark.Daymark"
HOME = Path.home()
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config"))
DATA = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")) / "daymark"
STATE = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "daymark"
AUTOSTART = CONFIG / "autostart" / f"{APP_ID}.desktop"
LAUNCHER = DATA.parent / "applications" / f"{APP_ID}.desktop"
SETTINGS = CONFIG / "daymark" / "settings.json"
DEFAULTS = dict(startup="Today", theme="System", font=11, notifications=True, reminder_at="09:00",
                snooze=15, tray=True, close_tray=True, priority=2, category=0,
                timer=25, breaks=5, focus_limit=3, backup_days=1, backup_location=str(DATA / "backups"),
                feedback=True, summary=True, add_key="Ctrl+N", search_key="Ctrl+F", undo_key="Ctrl+Z")


def settings() -> dict:
    try:
        return DEFAULTS | json.loads(SETTINGS.read_text())
    except FileNotFoundError:
        return DEFAULTS.copy()
    except (ValueError, OSError):
        logging.exception("Could not read settings")
        return DEFAULTS.copy()


def save_settings(values: dict) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    temp = SETTINGS.with_suffix(".tmp")
    temp.write_text(json.dumps(values, indent=2))
    temp.replace(SETTINGS)


def autostart(enabled: bool) -> None:
    if enabled:
        AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        system_locations = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
        candidates = [LAUNCHER, *(Path(folder) / "applications" / LAUNCHER.name
                                  for folder in system_locations.split(":") if folder)]
        launcher = next((path for path in candidates if path.is_file()), None)
        if launcher is None:
            raise FileNotFoundError("Install the Daymark desktop launcher before enabling autostart.")
        shutil.copyfile(launcher, AUTOSTART)
    else:
        AUTOSTART.unlink(missing_ok=True)


def notification_args(title: str, body: str, *options: str) -> list[str]:
    return ["--app-name=Daymark", f"--icon={APP_ID}", f"--hint=string:desktop-entry:{APP_ID}",
            *options, "--", title, escape(body)]


def notify(title: str, body: str) -> None:
    executable = shutil.which("notify-send")
    if executable:
        try:
            subprocess.Popen([executable, *notification_args(title, body)])
        except OSError:
            logging.exception("Could not send notification")


class ReminderNotification(QObject):
    """Read the native notification ID and any action without blocking Qt."""

    def __init__(self, parent, title: str, accepted, snoozed, failed):
        super().__init__(parent)
        self.accepted = accepted
        self.snoozed = snoozed
        self.failed = failed
        self.delivered = False
        self.output = bytearray()
        self.process = QProcess(self)
        self.process.setProgram(shutil.which("notify-send") or "notify-send")
        self.process.setArguments(notification_args(
            "Daymark reminder", title, "--print-id", "--action=snooze=Snooze", "--expire-time=12000"))
        self.process.readyReadStandardOutput.connect(self.read)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.errored)
        self.timeout = QTimer(self, interval=10000, singleShot=True)
        self.timeout.timeout.connect(self.process.kill)

    def start(self) -> None:
        self.timeout.start()
        self.process.start()

    def read(self) -> None:
        self.output.extend(bytes(self.process.readAllStandardOutput()))
        while b"\n" in self.output:
            line, _, self.output = self.output.partition(b"\n")
            if line.strip().isdigit() and not self.delivered:
                self.delivered = True
                self.timeout.stop()
                self.accepted()
            elif line.strip() == b"snooze" and self.delivered:
                self.snoozed()

    def finished(self, *_args) -> None:
        self.read()
        self.timeout.stop()
        if not self.delivered:
            self.failed()
        self.deleteLater()

    def errored(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.finished()


def reminder_due(task: dict, default_time: str) -> datetime | None:
    if task["done"] or not task["reminder"] or not task["due"]:
        return None
    if task["snooze"]:
        return datetime.fromisoformat(task["snooze"])
    if task["notified"]:
        return None
    return datetime.fromisoformat(task["due"] + "T" + (task["time"] or default_time))


class Scheduler(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.pending: set[int] = set()
        self.retry: dict[int, datetime] = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.run)
        QDBusConnection.systemBus().connect("org.freedesktop.login1", "/org/freedesktop/login1",
                                            "org.freedesktop.login1.Manager", "PrepareForSleep",
                                            self, "1wake(bool)")

    @Slot(bool)
    def wake(self, sleeping: bool) -> None:
        if not sleeping:
            self.run()

    def send(self, task: dict, due: datetime) -> None:
        ident = task["id"]
        self.pending.add(ident)
        sent = datetime.now().isoformat()

        def accepted() -> None:
            self.pending.discard(ident)
            self.retry.pop(ident, None)
            current = self.window.task(ident)
            if current and reminder_due(current, self.window.options["reminder_at"]) == due:
                self.window.store.save(dict(current, notified=sent, snooze=""))
                self.window.show_reminder(current)

        def snoozed() -> None:
            current = self.window.task(ident)
            if current and not current["done"] and current["notified"] == sent and not current["snooze"]:
                self.window.snooze(current)

        def failed() -> None:
            self.pending.discard(ident)
            self.retry[ident] = datetime.now() + timedelta(minutes=5)
            logging.warning("Desktop reminder delivery failed; retrying in five minutes")
            self.run()

        delivery = ReminderNotification(self, task["title"],
                                        lambda: self.window.guarded(accepted),
                                        lambda: self.window.guarded(snoozed), failed)
        delivery.start()

    def run(self) -> None:
        now = datetime.now()
        next_run = datetime.combine(now.date() + timedelta(days=1), time())
        try:
            self.window.backups()
            for task in self.window.store.tasks():
                if not task["done"] and task["due"] == now.date().isoformat() and task["time"]:
                    transition = datetime.fromisoformat(task["due"] + "T" + task["time"]) + timedelta(minutes=1)
                    if transition > now:
                        next_run = min(next_run, transition)
                if self.window.options["notifications"]:
                    due = reminder_due(task, self.window.options["reminder_at"])
                    if due is None:
                        continue
                    ident = task["id"]
                    if ident in self.pending:
                        continue
                    due = max(due, self.retry.get(ident, due))
                    if due <= now:
                        self.send(task, due=reminder_due(task, self.window.options["reminder_at"]))
                    else:
                        next_run = min(next_run, due)
            self.window.refresh()
        except Exception:
            logging.exception("Scheduled maintenance failed")
            next_run = min(next_run, now + timedelta(minutes=5))
        self.timer.start(max(100, int((next_run - now).total_seconds() * 1000)))
