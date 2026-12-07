"""Storage and scheduling acceptance tests."""
import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from daymark.desktop import reminder_due
from daymark.model import DEFAULT, next_due, recommendation, visible
from daymark.store import VERSION, Store


class DaymarkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = Store(self.root / "daymark.sqlite3")
        self.addCleanup(self.store.db.close)

    def test_persistence_order_category_removal_and_undo(self):
        category = self.store.category("Study", "#223344")
        first = self.store.save(dict(title="First", category=category))
        second = self.store.save(dict(title="Second", notes="Private"))
        self.store.reorder([second, first])
        self.store.delete_category(category)
        saved = self.store.tasks()
        self.assertEqual([t["id"] for t in saved], [second, first])
        self.assertIsNone(saved[1]["category"])
        self.store.delete(second)
        self.store.restore_task(saved[0])
        fresh = Store(self.store.path)
        try:
            self.assertEqual([t["title"] for t in fresh.tasks()], ["Second", "First"])
            self.assertEqual(fresh.tasks()[0]["notes"], "Private")
            self.assertEqual(fresh.tasks()[0]["id"], second)
        finally:
            fresh.db.close()

    def test_month_end_and_leap_year(self):
        task = dict(DEFAULT, due="2024-01-31", repeat=1, unit="months")
        self.assertEqual(next_due(task, date(2024, 1, 31)), "2024-02-29")
        task.update(due="2024-02-29", anchor=31)
        self.assertEqual(next_due(task, date(2024, 2, 29)), "2024-03-31")
        self.assertEqual(next_due(task, date(2024, 4, 15)), "2024-04-30")

    def test_missed_slots_and_early_completion(self):
        t = dict(DEFAULT, due="2026-11-01", repeat=1, unit="weeks")
        self.assertEqual(next_due(t, date(2026, 12, 7)), "2026-12-13")
        self.assertEqual(next_due(t, date(2026, 10, 30)), "2026-11-08")
        self.assertEqual(next_due(dict(t, basis="completion"), date(2026, 12, 7)), "2026-12-14")

    def test_complete_and_undo_transaction(self):
        self.store.save(dict(title="Water plants", repeat=1, due="2026-12-02",
                             subtasks=[dict(title="Kitchen", done=True)]))
        original = self.store.tasks()[0]
        receipt = self.store.complete(original, datetime(2026, 12, 7))
        previous, current = self.store.tasks()
        self.assertTrue(previous["done"])
        self.assertEqual(current["due"], "2026-12-08")
        self.assertFalse(current["subtasks"][0]["done"])
        self.store.undo_completion(receipt)
        self.assertEqual(self.store.tasks(), [original])

    def test_backup_restore_and_recovery(self):
        self.store.save(dict(title="Before"))
        snapshot = self.root / "snapshot.sqlite3"
        recovery = self.root / "recovery.sqlite3"
        self.store.backup(snapshot)
        self.store.save(dict(title="After"))
        self.store.restore(snapshot, recovery)
        self.assertEqual([t["title"] for t in self.store.tasks()], ["Before"])
        recovery_store = Store(recovery)
        try:
            self.assertEqual(len(recovery_store.tasks()), 2)
        finally:
            recovery_store.db.close()
        with self.assertRaises(FileExistsError):
            self.store.backup(snapshot)
        with self.assertRaises(ValueError):
            self.store.restore(self.store.path, recovery)

    def test_v1_migration_preserves_tasks(self):
        self.store.save(dict(title="Preserved"))
        original = self.store.tasks()
        with self.store.db:
            self.store.db.execute("DROP TABLE sessions")
            self.store.db.execute("DROP TABLE active_timer")
            self.store.db.execute("PRAGMA user_version=1")
        self.store.migrate()
        self.assertEqual(original, self.store.tasks())
        self.assertEqual(self.store.db.execute("PRAGMA user_version").fetchone()[0], VERSION)
        self.store.record("2026-12-07", 25, original[0]["id"])
        self.assertEqual(self.store.focus_seconds("2026-12-07"), 25)

    def test_newer_schema_refused(self):
        with self.store.db:
            self.store.db.execute(f"PRAGMA user_version={VERSION + 1}")
        with self.assertRaises(ValueError):
            self.store.migrate()

    def test_import_appends_and_rolls_back_partial_failure(self):
        category = self.store.category("Study", "#223344")
        self.store.save(dict(title="Practice", category=category))
        export = self.root / "export.json"
        self.store.export(export)
        self.assertEqual(self.store.import_json(export), 1)
        self.assertEqual([t["category"] for t in self.store.tasks()], [category, category])
        payload = json.loads(export.read_text())
        payload["categories"]["New"] = "#223344"
        payload["tasks"].append(dict(title=""))
        export.write_text(json.dumps(payload))
        with self.assertRaises(ValueError):
            self.store.import_json(export)
        self.assertEqual(len(self.store.tasks()), 2)
        self.assertNotIn("New", [name for name, _ in self.store.categories().values()])

    def test_reminder_snooze_and_view_date_boundaries(self):
        task = dict(DEFAULT, due="2026-12-07", time="09:30", reminder=True)
        self.assertEqual(reminder_due(task, "10:00"), datetime(2026, 12, 7, 9, 30))
        self.assertTrue(visible(task, "Today", datetime(2026, 12, 7, 10)))
        self.assertFalse(visible(task, "Overdue", datetime(2026, 12, 7, 9)))
        self.assertTrue(visible(task, "Overdue", datetime(2026, 12, 7, 10)))
        task.update(snooze="2026-12-07T10:15", notified="2026-12-07T09:30")
        self.assertEqual(reminder_due(task, "10:00"), datetime(2026, 12, 7, 10, 15))
        self.assertIsNone(reminder_due(dict(task, snooze=""), "10:00"))

    def test_recommendation_considers_energy_and_is_deterministic(self):
        tasks = [dict(DEFAULT, id=2, priority=0, energy=3), dict(DEFAULT, id=1, energy=1, minutes=3)]
        result = recommendation(tasks, 1, date(2026, 12, 7))
        self.assertEqual(result[0]["id"], 1)
        self.assertIn("fits your energy", result[1])

    def test_csv_round_trip_special_characters(self):
        import csv

        title = 'Recheck “A, B”, with "quotes"'
        notes = "First line\nSecond line"
        self.store.save(dict(title=title, notes=notes, tags=["café", "開発"]))
        path = self.root / "tasks.csv"
        self.store.export(path, csv_format=True)
        with path.open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], title)
        self.assertEqual(rows[0]["notes"], notes)
        self.assertEqual(json.loads(rows[0]["tags"]), ["café", "開発"])

    def test_restore_rejects_unrelated_database_without_changing_tasks(self):
        self.store.save(dict(title="Keep me"))
        invalid = self.root / "unrelated.sqlite3"
        other = sqlite3.connect(invalid)
        other.execute("CREATE TABLE unrelated (data TEXT)")
        other.close()
        safety = self.root / "recovery.sqlite3"
        with self.assertRaises(ValueError):
            self.store.restore(invalid, safety)
        self.assertEqual([task["title"] for task in self.store.tasks()], ["Keep me"])
        self.assertFalse(safety.exists())

    def test_restore_preserves_focus_history_and_clears_stale_timer(self):
        self.store.save_timer(dict(phase="Focus"), ("2026-12-07", 300, None))
        backup = self.root / "with-timer.sqlite3"
        self.store.backup(backup)
        self.store.save_timer(None, ("2026-12-07", 120, None))
        self.store.restore(backup, self.root / "recovery.sqlite3")
        self.assertIsNone(self.store.active_timer())
        self.assertEqual(self.store.focus_seconds("2026-12-07"), 300)

    def test_recurrence_matches_calendar_reference_across_many_months(self):
        from calendar import monthrange
        from datetime import timedelta
        from random import Random

        rng = Random(241)
        for _ in range(600):
            start = date(2010, 1, 1) + timedelta(days=rng.randrange(8000))
            today = start + timedelta(days=rng.randrange(-30, 1600))
            interval = rng.randrange(1, 6)
            unit = rng.choice(("days", "weeks", "months"))
            task = dict(DEFAULT, due=start.isoformat(), repeat=interval, unit=unit)
            expected = start
            while expected == start or expected <= today:
                if unit == "months":
                    year, month = divmod(expected.year * 12 + expected.month - 1 + interval, 12)
                    expected = date(year, month + 1, min(start.day, monthrange(year, month + 1)[1]))
                else:
                    expected += timedelta(days=interval * (7 if unit == "weeks" else 1))
            self.assertEqual(next_due(task, today), expected.isoformat(), (task, today))

    def test_autostart_finds_user_then_packaged_desktop_entry(self):
        import os
        from unittest.mock import patch

        from daymark import desktop
        user_launcher = self.root / "user" / "applications" / f"{desktop.APP_ID}.desktop"
        system_root = self.root / "system"
        system_launcher = system_root / "applications" / user_launcher.name
        system_launcher.parent.mkdir(parents=True)
        system_launcher.write_text("[Desktop Entry]\nExec=daymark\n")
        entry = self.root / "config" / "autostart" / user_launcher.name
        with patch.object(desktop, "LAUNCHER", user_launcher), patch.object(
                desktop, "AUTOSTART", entry), patch.dict(os.environ, {"XDG_DATA_DIRS": str(system_root)}):
            desktop.autostart(True)
            self.assertEqual(entry.read_text(), system_launcher.read_text())
            user_launcher.parent.mkdir(parents=True)
            user_launcher.write_text("[Desktop Entry]\nExec=/home/user/.local/bin/daymark\n")
            desktop.autostart(True)
            self.assertEqual(entry.read_text(), user_launcher.read_text())
            desktop.autostart(False)
            self.assertFalse(entry.exists())
