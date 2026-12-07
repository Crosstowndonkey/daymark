"""Native task, settings and timer configuration dialogs."""
from datetime import date, datetime

from PySide6.QtCore import QDate, Qt, QTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QKeySequenceEdit, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QSpinBox, QTextEdit,
                               QTimeEdit, QVBoxLayout, QWidget)

from . import desktop
from .model import ENERGIES, PRIORITIES


def combo(values, value=None) -> QComboBox:
    field = QComboBox()
    for label, data in values:
        field.addItem(label, data)
    index = field.findData(value)
    if index >= 0:
        field.setCurrentIndex(index)
    return field


def spin(low: int, high: int, value: int, suffix: str = "") -> QSpinBox:
    field = QSpinBox()
    field.setRange(low, high)
    field.setValue(value)
    field.setSuffix(suffix)
    return field


def check(value: bool, label: str = "") -> QCheckBox:
    field = QCheckBox(label)
    field.setChecked(value)
    return field


def row(*items) -> QWidget:
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    for item in items:
        layout.addWidget(item)
    return widget


class Form(QDialog):
    def __init__(self, parent, title: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(530, 660)
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        contents = QWidget()
        self.form = QFormLayout(contents)
        scroll.setWidget(contents)
        layout.addWidget(scroll)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)


class TaskForm(Form):
    def __init__(self, parent, task: dict, categories: dict):
        super().__init__(parent, "Task details")
        self.task = task
        self.title = QLineEdit(task["title"])
        self.form.addRow("Title", self.title)
        self.title.textChanged.connect(lambda value: self.buttons.button(
            QDialogButtonBox.StandardButton.Save).setEnabled(bool(value.strip())))
        self.description = QTextEdit(task["description"])
        self.notes = QTextEdit(task["notes"])
        for label, field in (("Description", self.description), ("Notes", self.notes)):
            field.setAcceptRichText(False)
            field.setFixedHeight(64)
            self.form.addRow(label, field)
        self.priority = combo([(p, i) for i, p in enumerate(PRIORITIES)], task["priority"])
        self.category = combo([("Uncategorised", None), *((name, ident) for ident, (name, _) in categories.items())],
                              task["category"])
        self.tags = QLineEdit(", ".join(task["tags"]))
        self.tags.setPlaceholderText("Separate tags with commas")
        self.energy = combo([(label, i) for i, label in enumerate(ENERGIES)], task["energy"])
        self.duration = combo([("Unspecified", 0), ("Under 5 minutes", 3), ("5–15 minutes", 10),
                               ("15–30 minutes", 20), ("30–60 minutes", 45), ("Over an hour", 90),
                               ("Custom", -1)], task["minutes"])
        if self.duration.findData(task["minutes"]) < 0:
            self.duration.setCurrentIndex(self.duration.findData(-1))
        self.minutes = spin(1, 1440, task["minutes"] or 25, " min")
        self.minutes.setEnabled(self.duration.currentData() == -1)
        self.duration.currentIndexChanged.connect(lambda: self.minutes.setEnabled(self.duration.currentData() == -1))
        for label, field in (("Priority", self.priority), ("Category", self.category),
                             ("Tags", self.tags), ("Energy required", self.energy),
                             ("Estimated effort", row(self.duration, self.minutes))):
            self.form.addRow(label, field)
        self.has_date = check(bool(task["due"]), "Due on")
        self.date = QDateEdit(QDate.fromString(task["due"] or date.today().isoformat(), Qt.DateFormat.ISODate))
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("ddd, dd MMM yyyy")
        self.has_time = check(bool(task["time"]), "At")
        self.time = QTimeEdit(QTime.fromString(task["time"] or "09:00", "HH:mm"))
        self.time.setDisplayFormat("HH:mm")
        self.reminder = check(task["reminder"], "Send a desktop reminder")
        self.form.addRow("Schedule", row(self.has_date, self.date))
        self.form.addRow("", row(self.has_time, self.time))
        self.form.addRow("", self.reminder)
        self.has_date.toggled.connect(self.sync_date)
        self.has_time.toggled.connect(self.sync_date)
        self.sync_date()
        self.repeat = spin(0, 365, task["repeat"])
        self.repeat.setSpecialValueText("Never")
        self.unit = combo([(unit, unit) for unit in ("days", "weeks", "months")], task["unit"])
        self.basis = combo([("Scheduled date", "scheduled"), ("Completion date", "completion")], task["basis"])
        self.form.addRow("Repeat every", row(self.repeat, self.unit))
        self.form.addRow("Repeat from", self.basis)
        self.subtasks = QListWidget()
        self.subtasks.setMinimumHeight(115)
        for item in task["subtasks"]:
            self.add_subtask(item["title"], item["done"])
        new = QLineEdit()
        new.setPlaceholderText("New subtask")
        add = QPushButton("Add")
        remove = QPushButton("Remove selected")
        for button in (add, remove):
            button.setAutoDefault(False)
        def add_new() -> None:
            if new.text().strip():
                self.add_subtask(new.text().strip(), False)
                new.clear()
        add.clicked.connect(add_new)
        new.returnPressed.connect(add_new)
        remove.clicked.connect(lambda: self.subtasks.takeItem(self.subtasks.currentRow()))
        self.form.addRow("Subtasks", self.subtasks)
        self.form.addRow("", row(new, add, remove))

    def sync_date(self) -> None:
        enabled = self.has_date.isChecked()
        for item in (self.date, self.has_time, self.reminder):
            item.setEnabled(enabled)
        self.time.setEnabled(enabled and self.has_time.isChecked())

    def add_subtask(self, title: str, done: bool) -> None:
        item = QListWidgetItem(title, self.subtasks)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if done else Qt.CheckState.Unchecked)

    def values(self) -> dict:
        subtasks = [self.subtasks.item(i) for i in range(self.subtasks.count())]
        due = self.date.date().toString(Qt.DateFormat.ISODate) if self.has_date.isChecked() else ""
        time = self.time.time().toString("HH:mm") if due and self.has_time.isChecked() else ""
        changed = (due, time, self.reminder.isChecked()) != (self.task["due"], self.task["time"], self.task["reminder"])
        duration = self.duration.currentData()
        return dict(self.task, title=self.title.text(), description=self.description.toPlainText(),
                    notes=self.notes.toPlainText(), priority=self.priority.currentData(),
                    category=self.category.currentData(), tags=list(dict.fromkeys(
                        tag.strip() for tag in self.tags.text().split(",") if tag.strip())),
                    energy=self.energy.currentData(), minutes=self.minutes.value() if duration == -1 else duration,
                    due=due, time=time, reminder=bool(due and self.reminder.isChecked()),
                    repeat=self.repeat.value(), unit=self.unit.currentData(), basis=self.basis.currentData(),
                    anchor=0 if due != self.task["due"] else self.task["anchor"],
                    notified="" if changed else self.task["notified"], snooze="" if changed else self.task["snooze"],
                    postponed=self.task["postponed"] + int(bool(self.task["due"] and due > self.task["due"])),
                    subtasks=[dict(title=item.text(), done=item.checkState() == Qt.CheckState.Checked)
                              for item in subtasks if item.text().strip()])


class SettingsForm(Form):
    def __init__(self, parent, values: dict, categories: dict):
        super().__init__(parent, "Daymark settings")
        self.fields = {}
        def add(key, name, field):
            self.fields[key] = field
            self.form.addRow(name, field)
        add("autostart", "Open at login", check(desktop.AUTOSTART.exists()))
        for key, label, choices in (
            ("startup", "Startup view", ("Today", "Focus")),
            ("theme", "Appearance", ("System", "Light", "Dark")),
        ):
            add(key, label, combo([(choice, choice) for choice in choices], values[key]))
        for key, label, low, high, suffix in (
            ("font", "Font size", 9, 24, " pt"),
            ("snooze", "Snooze reminders for", 1, 1440, " min"),
            ("timer", "Default focus duration", 1, 180, " min"),
            ("breaks", "Default break duration", 0, 60, " min"),
            ("focus_limit", "Daily focus limit", 1, 3, ""),
            ("backup_days", "Automatic backup interval", 0, 90, " days"),
        ):
            field = spin(low, high, values[key], suffix)
            if key in ("breaks", "backup_days"):
                field.setSpecialValueText("Off")
            add(key, label, field)
        for key, label in (
            ("notifications", "Desktop notifications"), ("tray", "Show system tray icon"),
            ("close_tray", "Keep running when window closes"), ("feedback", "Completion feedback"),
            ("summary", "Show daily summary"),
        ):
            add(key, label, check(values[key]))
        time = QTimeEdit(QTime.fromString(values["reminder_at"], "HH:mm"))
        time.setDisplayFormat("HH:mm")
        add("reminder_at", "Reminder time for date-only tasks", time)
        add("priority", "Default priority", combo([(p, i) for i, p in enumerate(PRIORITIES)], values["priority"]))
        add("category", "Default category", combo([("Uncategorised", 0), *((v[0], k) for k, v in categories.items())],
                                                  values["category"]))
        add("backup_location", "Backup folder", QLineEdit(values["backup_location"]))
        for key, label in (("add_key", "Quick add shortcut"), ("search_key", "Search shortcut"),
                           ("undo_key", "Undo shortcut")):
            add(key, label, QKeySequenceEdit(values[key]))
        self.form.addRow("Global shortcuts", QLineEdit("daymark --add", readOnly=True))
        self.form.addRow("", QLineEdit("daymark", readOnly=True))

    def values(self) -> dict:
        readers = {QCheckBox: lambda x: x.isChecked(), QComboBox: lambda x: x.currentData(),
                   QSpinBox: lambda x: x.value(), QTimeEdit: lambda x: x.time().toString("HH:mm"),
                   QLineEdit: lambda x: x.text().strip(), QKeySequenceEdit: lambda x: x.keySequence().toString()}
        return {key: readers[type(field)](field) for key, field in self.fields.items()}
