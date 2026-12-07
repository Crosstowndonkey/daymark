"""Offscreen tests covering the normal Qt task entry points."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from daymark.desktop import DEFAULTS
from daymark.forms import SettingsForm, TaskForm
from daymark.store import Store
from daymark.window import Window


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "test.sqlite3")
        self.addCleanup(self.store.db.close)
        self.window = Window(self.store, DEFAULTS | dict(backup_days=0, tray=False, notifications=False))
        self.addCleanup(self.window.deleteLater)

    def test_quick_add_focus_completion_history_and_undo(self):
        w = self.window
        w.quick.setText("Pack my bag")
        QTest.keyClick(w.quick, Qt.Key.Key_Return)
        self.assertEqual(w.tasks.count(), 1)
        w.tasks.setCurrentRow(0)
        w.toggle_focus()
        w.set_view("Focus")
        self.assertEqual(w.tasks.count(), 1)
        w.tasks.item(0).setCheckState(Qt.CheckState.Checked)
        self.app.processEvents()
        self.assertEqual(w.tasks.count(), 0)
        w.set_view("Completed")
        w.search.setText("pack bag")
        self.assertEqual(w.tasks.count(), 1)
        w.undo()
        w.set_view("Focus")
        self.assertEqual(w.tasks.count(), 1)

    def test_dialog_roundtrips(self):
        w = self.window
        w.quick.setText("Write a note")
        w.quick_add()
        task = self.store.tasks()[0]
        form = TaskForm(w, task, self.store.categories())
        form.add_subtask("Draft", True)
        form.notes.setPlainText("Reference material")
        updated = form.values()
        self.assertEqual(updated["notes"], "Reference material")
        self.assertEqual(updated["subtasks"], [dict(title="Draft", done=True)])
        settings = SettingsForm(w, w.options, self.store.categories())
        self.assertEqual(settings.values()["startup"], "Today")

    def test_manual_order_persists_after_qt_row_move(self):
        from PySide6.QtCore import QModelIndex
        w = self.window
        for title in ("First", "Second", "Third"):
            w.quick.setText(title)
            w.quick_add()
        self.assertTrue(w.tasks.model().moveRows(QModelIndex(), 0, 1, QModelIndex(), 3))
        self.assertEqual([task["title"] for task in self.store.tasks()], ["Second", "Third", "First"])
        w.refresh()
        self.assertTrue(w.tasks.item(0).text().startswith("Second"))

    def test_task_timer_pause_restart_resume_and_time_record(self):
        from datetime import date
        from unittest.mock import patch

        from daymark.timer import FocusTimer
        w = self.window
        ident = self.store.save(dict(title="Focus task"))
        clock = [10000.0]
        with patch.object(FocusTimer, "now", lambda _: clock[0]), patch.object(
                FocusTimer, "boot_now", lambda _: clock[0]):
            timer = w.focus_timer
            timer.open_for(w.task(ident))
            timer.toggle()
            clock[0] += 5
            timer.toggle()
            self.assertEqual(timer.start_button.text(), "Resume")
            clock[0] += 100
            restarted = FocusTimer(w)
            restarted.reload()
            self.assertEqual(restarted.start_button.text(), "Resume")
            restarted.toggle()
            clock[0] += 5
            restarted.stop()
        session = self.store.db.execute("SELECT day,seconds,task_id FROM sessions").fetchone()
        self.assertEqual(session, (date.today().isoformat(), 10, ident))
        self.assertIsNone(self.store.active_timer())

    def test_running_timer_recovers_after_deadline_without_double_record(self):
        from unittest.mock import patch

        from daymark.timer import FocusTimer
        w = self.window
        clock = [10000.0]
        with patch.object(FocusTimer, "now", lambda _: clock[0]), patch.object(
                FocusTimer, "boot_now", lambda _: clock[0]):
            timer = w.focus_timer
            timer.open_for(None)
            timer.preset.setCurrentIndex(0)
            timer.breaks.setValue(5)
            timer.toggle()
            timer.timer.stop()
            clock[0] += 330
            restarted = FocusTimer(w)
            restarted.reload()
            self.assertEqual(restarted.state["phase"], "Break")
            self.assertEqual(restarted.remaining(), 270)
            restarted.timer.stop()
            clock[0] += 300
            restarted.reload()
            self.assertIsNone(restarted.state)
        self.assertEqual(self.store.db.execute("SELECT seconds FROM sessions").fetchall(), [(300,)])

    def test_notification_acknowledgement_and_snooze(self):
        from datetime import date
        from unittest.mock import patch

        w = self.window
        ident = self.store.save(dict(title="Reminder test", due=date.today().isoformat(),
                                     time="00:00", reminder=True))
        sender = self.store.path.parent / "notify-simulator"
        sender.write_text("#!/bin/sh\nprintf '42\\nsnooze\\n'\n")
        sender.chmod(0o700)
        w.options["notifications"] = True
        with patch("daymark.desktop.shutil.which", return_value=str(sender)):
            w.scheduler.run()
            for _ in range(50):
                QTest.qWait(10)
                if w.task(ident)["snooze"]:
                    break
        self.assertTrue(w.task(ident)["notified"])
        self.assertTrue(w.task(ident)["snooze"])
        self.assertNotIn(ident, w.scheduler.pending)

    def test_backup_rotation_keeps_seven_and_respects_frequency(self):
        from datetime import datetime, timedelta

        w = self.window
        folder = self.store.path.parent / "backups"
        w.options.update(backup_days=1, backup_location=str(folder))
        today = datetime.now()
        for days in range(10, 1, -1):
            old = today - timedelta(days=days)
            snapshot = folder / f"daymark-auto-{old:%Y%m%d-%H%M%S-%f}.sqlite3"
            self.store.backup(snapshot)
            os.utime(snapshot, (old.timestamp(), old.timestamp()))
        manual = folder / "manual.sqlite3"
        self.store.backup(manual)
        w.backups()
        remaining = sorted(folder.glob("daymark-auto-*.sqlite3"))
        self.assertEqual(len(remaining), 7)
        self.assertTrue(manual.exists())
        w.backups()
        self.assertEqual(sorted(folder.glob("daymark-auto-*.sqlite3")), remaining)

    def test_failed_notification_schedules_retry_without_marking_delivered(self):
        from datetime import date, datetime
        from unittest.mock import patch

        w = self.window
        ident = self.store.save(dict(title="Retry test", due=date.today().isoformat(),
                                     time="00:00", reminder=True))
        w.options["notifications"] = True
        with patch("daymark.desktop.shutil.which", return_value="/nonexistent/notify-send"):
            with self.assertLogs(level="WARNING"):
                w.scheduler.run()
                for _ in range(50):
                    QTest.qWait(10)
                    if ident in w.scheduler.retry:
                        break
        self.assertFalse(w.task(ident)["notified"])
        self.assertNotIn(ident, w.scheduler.pending)
        self.assertGreater((w.scheduler.retry[ident] - datetime.now()).total_seconds(), 290)

    def test_undo_completion_does_not_discard_edits_to_next_occurrence(self):
        """An old undo cannot delete a later edit to a recurring task."""
        w = self.window
        ident = self.store.save(dict(title="Water plants", repeat=1))
        w.complete(w.task(ident))
        successor = next(task for task in self.store.tasks() if task["id"] != ident)
        self.store.save(dict(successor, notes="Use the rain barrel"))
        w.changed("Task saved.")
        w.undo()
        self.assertEqual(w.task(successor["id"])["notes"], "Use the rain barrel")
        self.assertTrue(w.task(ident)["done"])
        self.assertIn("Undo expired", w.feedback.text())
        self.assertFalse(w.undo_button.isEnabled())

    def test_postpone_undo_preserves_a_later_edit(self):
        w = self.window
        ident = self.store.save(dict(title="Reschedule me"))
        w.postpone(w.task(ident))
        current = w.task(ident)
        self.store.save(dict(current, notes="A later edit"))
        w.undo()
        self.assertEqual(w.task(ident)["notes"], "A later edit")
        self.assertEqual(w.task(ident)["due"], current["due"])
        self.assertIn("Undo expired", w.feedback.text())


    def test_activation_retries_while_first_instance_starts(self):
        from unittest.mock import Mock, patch

        from daymark.__main__ import forward_activation
        busy, ready = Mock(), Mock()
        busy.waitForConnected.return_value = False
        ready.waitForConnected.return_value = True
        with patch("daymark.__main__.QLocalSocket", side_effect=[busy, ready]), patch(
                "daymark.__main__.time.sleep"):
            self.assertTrue(forward_activation("/tmp/test-daymark", "add"))
        busy.write.assert_not_called()
        ready.write.assert_called_once_with(b"add")
