"""Transactional task storage, interchange and SQLite snapshots."""
import csv
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

from .model import CATEGORIES, DEFAULT, next_due

VERSION = 4


class UndoConflict(ValueError):
    """The task changed after the action being undone."""


@dataclass(frozen=True)
class CompletionUndo:
    original: dict
    completed: dict
    successor: dict | None


def checked(raw: dict) -> dict:
    title = raw["title"]
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Each task needs a title.")
    task = {key: raw.get(key, value) for key, value in DEFAULT.items()}
    for key, default in DEFAULT.items():
        if key != "category" and type(task[key]) is not type(default):
            raise ValueError(f"Invalid task field {key}.")
    for key in ("due", "focus"):
        if task[key]:
            task[key] = date.fromisoformat(task[key]).isoformat()
    if task["time"] and not re.fullmatch(r"[0-9]{2}:[0-9]{2}", task["time"]):
        raise ValueError("Time must use HH:MM.")
    if task["time"]:
        time.fromisoformat(task["time"])
    for key in ("snooze", "notified", "done"):
        if task[key] and datetime.fromisoformat(task[key]).tzinfo is not None:
            raise ValueError("Use local timestamps.")
    if (task["priority"] not in range(4) or task["energy"] not in range(4)
            or not 0 <= task["repeat"] <= 365 or task["unit"] not in ("days", "weeks", "months")
            or task["basis"] not in ("scheduled", "completion")
            or not 0 <= task["anchor"] <= 31 or task["minutes"] < 0 or task["postponed"] < 0):
        raise ValueError("Task values are outside their supported ranges.")
    if not all(isinstance(tag, str) for tag in task["tags"]):
        raise ValueError("Tags must be text.")
    if not all(isinstance(item, dict) and isinstance(item.get("title"), str)
               and type(item.get("done")) is bool for item in task["subtasks"]):
        raise ValueError("Invalid subtask.")
    return dict(task, title=title.strip())


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.migrate()

    def migrate(self) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > VERSION:
            raise ValueError("This database was created by a newer Daymark.")
        with self.db:
            self.db.execute("BEGIN")
            if version < 1:
                self.db.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, body TEXT)")
                self.db.execute("CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE COLLATE NOCASE, color TEXT)")
                self.db.executemany("INSERT INTO categories(name,color) VALUES (?,?)", CATEGORIES.items())
            if version < 2:
                self.db.execute("CREATE TABLE sessions (day TEXT, seconds INTEGER)")
            if version < 3:
                self.db.execute("ALTER TABLE sessions ADD COLUMN task_id INTEGER")
            if version < 4:
                self.db.execute("CREATE TABLE active_timer (id INTEGER PRIMARY KEY CHECK (id=1), body TEXT NOT NULL)")
            self.db.execute(f"PRAGMA user_version={VERSION}")

    def categories(self) -> dict:
        return {i: (name, color) for i, name, color in self.db.execute("SELECT * FROM categories ORDER BY name")}

    def category(self, name: str, color: str, ident: int | None = None) -> int:
        if not name.strip() or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("Enter a name and valid colour.")
        with self.db:
            if ident is None:
                return self.db.execute("INSERT INTO categories(name,color) VALUES (?,?)",
                                       (name.strip(), color)).lastrowid
            self.db.execute("UPDATE categories SET name=?,color=? WHERE id=?", (name.strip(), color, ident))
            return ident

    def delete_category(self, ident: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM categories WHERE id=?", (ident,))
            for task in self.tasks():
                if task["category"] == ident:
                    self.put(dict(task, category=None))

    def tasks(self) -> list[dict]:
        return [dict(json.loads(body), id=i, position=p)
                for i, p, body in self.db.execute("SELECT * FROM tasks ORDER BY position,id")]

    def task(self, ident: int) -> dict | None:
        row = self.db.execute("SELECT position,body FROM tasks WHERE id=?", (ident,)).fetchone()
        return dict(json.loads(row[1]), id=ident, position=row[0]) if row else None

    def put(self, raw: dict) -> int:
        task = checked(raw)
        category = raw.get("category")
        task["category"] = category if type(category) is int and category in self.categories() else None
        task["created"] = raw.get("created") or datetime.now().isoformat(timespec="seconds")
        if not isinstance(task["created"], str):
            raise ValueError("Invalid creation date.")
        datetime.fromisoformat(task["created"])
        body = json.dumps(task, ensure_ascii=False)
        if "id" in raw:
            self.db.execute("UPDATE tasks SET body=? WHERE id=?", (body, raw["id"]))
            return raw["id"]
        return self.db.execute(
            "INSERT INTO tasks(position,body) VALUES ((SELECT COALESCE(MAX(position),0)+1 FROM tasks),?)",
            (body,)).lastrowid

    def save(self, task: dict) -> int:
        with self.db:
            return self.put(task)

    def delete(self, ident: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM tasks WHERE id=?", (ident,))

    def restore_task(self, task: dict) -> None:
        with self.db:
            self.db.execute("INSERT INTO tasks(id,position,body) VALUES (?,?,?)",
                            (task["id"], task["position"], "{}"))
            self.put(task)

    def complete(self, task: dict, now: datetime) -> CompletionUndo:
        with self.db:
            self.put(dict(task, done=now.isoformat(), snooze=""))
            completed = self.task(task["id"])
            if completed is None:
                raise UndoConflict("This task is no longer available.")
            successor = None
            if task["repeat"]:
                new = {key: value for key, value in task.items() if key not in ("id", "created")}
                anchor = task["anchor"] or (date.fromisoformat(task["due"]).day if task["due"] else now.day)
                successor_id = self.put(dict(
                    new, due=next_due(task, now.date()), focus="", done="", notified="", snooze="",
                    postponed=0, anchor=anchor, subtasks=[dict(item, done=False) for item in task["subtasks"]]))
                successor = self.task(successor_id)
            return CompletionUndo(task, completed, successor)

    def require_unchanged(self, expected: dict) -> None:
        current = self.task(expected["id"])
        # Manual reordering does not change which task fields undo may restore.
        if current is None or any(current[key] != value for key, value in expected.items() if key != "position"):
            raise UndoConflict("Undo expired because a task involved in that action changed.")

    def undo_completion(self, receipt: CompletionUndo) -> None:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.require_unchanged(receipt.completed)
            if receipt.successor is not None:
                self.require_unchanged(receipt.successor)
                self.db.execute("DELETE FROM tasks WHERE id=?", (receipt.successor["id"],))
            self.put(receipt.original)

    def undo_update(self, original: dict, updated: dict) -> None:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.require_unchanged(updated)
            self.put(original)

    def reorder(self, ids: list[int]) -> None:
        with self.db:
            selected = set(ids)
            positions = sorted(p for i, p in self.db.execute("SELECT id,position FROM tasks") if i in selected)
            self.db.executemany("UPDATE tasks SET position=? WHERE id=?", zip(positions, ids))

    def active_timer(self) -> dict | None:
        row = self.db.execute("SELECT body FROM active_timer WHERE id=1").fetchone()
        return json.loads(row[0]) if row else None

    def save_timer(self, state: dict | None, session: tuple[str, int, int | None] | None = None) -> None:
        """Checkpoint the timer and any finished focus time in one transaction."""
        with self.db:
            if state is None:
                self.db.execute("DELETE FROM active_timer WHERE id=1")
            else:
                self.db.execute("INSERT OR REPLACE INTO active_timer VALUES (1,?)", (json.dumps(state),))
            if session is not None:
                self.db.execute("INSERT INTO sessions VALUES (?,?,?)", session)

    def record(self, day: str, seconds: int, task_id: int | None = None) -> None:
        with self.db:
            self.db.execute("INSERT INTO sessions VALUES (?,?,?)", (day, seconds, task_id))

    def focus_seconds(self, day: str) -> int:
        return self.db.execute("SELECT COALESCE(SUM(seconds),0) FROM sessions WHERE day=?", (day,)).fetchone()[0]

    def backup(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb"):
            pass
        try:
            other = sqlite3.connect(path)
            try:
                self.db.backup(other)
            finally:
                other.close()
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def restore(self, path: Path, safety: Path) -> None:
        if path.resolve() == self.path.resolve():
            raise ValueError("Choose a backup file separate from the active database.")
        source = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        staging = sqlite3.connect(":memory:")
        try:
            if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Backup integrity check failed.")
            source.backup(staging)
            candidate = object.__new__(Store)
            candidate.db = staging
            if not staging.execute("PRAGMA user_version").fetchone()[0]:
                raise ValueError("This is not a Daymark backup.")
            candidate.migrate()
            candidate.categories()
            for task in candidate.tasks():
                checked(task)
            candidate.focus_seconds("")
            # A restored backup replaces history without reviving an old countdown.
            candidate.save_timer(None)
            self.backup(safety)
            staging.backup(self.db)
        finally:
            staging.close()
            source.close()

    def export(self, path: Path, csv_format: bool = False) -> None:
        categories = self.categories()
        rows = [dict(task, category=categories.get(task["category"], (None, None))[0])
                for task in self.tasks()]
        with path.open("w", encoding="utf-8", newline="") as file:
            if csv_format:
                writer = csv.DictWriter(file, fieldnames=["title", *DEFAULT, "created", "id", "position"])
                writer.writeheader()
                writer.writerows({key: json.dumps(value, ensure_ascii=False) if isinstance(value, list)
                                  else value for key, value in row.items()} for row in rows)
            else:
                json.dump(dict(format=1, tasks=rows, categories=dict(categories.values())),
                          file, ensure_ascii=False, indent=2)

    def import_json(self, path: Path) -> int:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("format") != 1 or not isinstance(payload.get("tasks"), list):
            raise ValueError("Choose a Daymark JSON export.")
        with self.db:
            self.db.execute("BEGIN")
            names = {name.casefold(): ident for ident, (name, _) in self.categories().items()}
            for name, color in payload.get("categories", {}).items():
                if name.casefold() not in names:
                    if not name.strip() or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                        raise ValueError("Invalid imported category.")
                    names[name.casefold()] = self.db.execute(
                        "INSERT INTO categories(name,color) VALUES (?,?)", (name, color)).lastrowid
            for row in payload["tasks"]:
                task = checked(row)
                category = row.get("category")
                self.put(dict(task, created=row.get("created"), category=names.get(category.casefold()) if category else None))
        return len(payload["tasks"])
