"""Daymark's main window, task actions and desktop affordances."""
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QByteArray, QEasingCurve, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QColorDialog, QFileDialog, QFrame, QGraphicsOpacityEffect,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter, QStackedWidget,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from . import desktop
from .desktop import Scheduler
from .forms import SettingsForm, TaskForm, combo
from .model import DEFAULT, ENERGIES, PRIORITIES, recommendation, visible
from .store import Store, UndoConflict
from .timer import FocusTimer

VIEWS = ("Today", "Focus", "Upcoming", "Overdue", "Inbox", "All Tasks", "Completed")
PALETTES = ("#b63146", "#9c480f", "#265bb1", "#596574"), ("#ff8797", "#ffac72", "#91b9ff", "#b4bfcc")
ROLE = Qt.ItemDataRole.UserRole


def button(label: str, action) -> QPushButton:
    widget = QPushButton(label)
    widget.clicked.connect(action)
    return widget


class Window(QMainWindow):
    def __init__(self, store: Store, options: dict):
        super().__init__()
        self.store = store
        self.options = options
        self.system_palette = QApplication.palette()
        self.view = options["startup"]
        self.undo_action = None
        self.leaving = False
        self.alert_task = None
        self.rendering = False
        self.setWindowTitle("Daymark")
        self.setWindowIcon(QIcon.fromTheme(desktop.APP_ID))
        if self.windowIcon().isNull():
            self.setWindowIcon(QIcon(str(Path(__file__).resolve().parent.parent / "daymark.svg")))
        self.resize(1110, 740)
        if options.get("geometry"):
            self.restoreGeometry(QByteArray.fromBase64(options["geometry"].encode()))
        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(16, 16, 16, 12)
        outer.setSpacing(0)
        self.splitter = QSplitter()
        outer.addWidget(self.splitter)
        self.sidebar = QFrame(objectName="sidebar")
        side = QVBoxLayout(self.sidebar)
        brand = QLabel("Daymark", objectName="brand")
        side.addWidget(brand)
        self.nav = QListWidget(objectName="navigation")
        self.nav.setAccessibleName("Task views")
        self.nav.currentItemChanged.connect(self.navigate)
        self.nav.customContextMenuRequested.connect(self.category_menu)
        self.nav.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        side.addWidget(self.nav)
        side.addWidget(button("＋ Category", self.add_category))
        side.addWidget(button("Settings", self.edit_settings))
        self.splitter.addWidget(self.sidebar)

        center = QWidget()
        main = QVBoxLayout(center)
        main.setContentsMargins(19, 7, 19, 0)
        main.setSpacing(11)
        self.date_label = QLabel(objectName="dateLabel")
        menu = QPushButton("Menu")
        actions = QMenu(menu)
        for label, call in (
            ("Settings", self.edit_settings), ("Start focus timer", self.timer_dialog),
            ("Daily summary", self.show_summary), ("Create backup…", self.manual_backup),
            ("Restore backup…", self.restore_backup), ("Export JSON…", lambda: self.export(False)),
            ("Export CSV…", lambda: self.export(True)), ("Import JSON…", self.import_tasks),
            ("Quit", self.quit),
        ):
            actions.addAction(label, call)
        menu.setMenu(actions)
        toolbar = QHBoxLayout()
        toolbar.addWidget(button("☰", lambda: self.sidebar.setVisible(not self.sidebar.isVisible())))
        toolbar.itemAt(0).widget().setAccessibleName("Toggle sidebar")
        toolbar.addWidget(self.date_label)
        toolbar.addStretch()
        toolbar.addWidget(menu)
        main.addLayout(toolbar)
        heading = QHBoxLayout()
        self.heading = QLabel(objectName="heading")
        heading.addWidget(self.heading, 1)
        heading.addWidget(button("What should I do next?", self.choose))
        main.addLayout(heading)
        self.summary = QLabel(objectName="summary")
        self.summary.setWordWrap(True)
        main.addWidget(self.summary)
        self.quick = QLineEdit(placeholderText="Add a task and press Enter")
        self.quick.setAccessibleName("Quick add task")
        self.quick.returnPressed.connect(self.quick_add)
        main.addWidget(self.quick)
        filters = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search tasks")
        self.search.setClearButtonEnabled(True)
        self.sort = combo([(label, key) for label, key in
                           (("Manual", "manual"), ("Priority", "priority"), ("Due date", "due"), ("Created", "created"))],
                          options.get("sort", "manual"))
        self.energy = combo([(label + " energy" if i else "Any energy", i) for i, label in enumerate(ENERGIES)])
        self.effort = combo([("Any duration", 0), ("Under 5 min", 4), ("Up to 15 min", 15),
                             ("Up to 30 min", 30), ("Up to 60 min", 60), ("Over an hour", -1)])
        for label, widget in (("Search tasks", self.search), ("Sort tasks", self.sort),
                              ("Filter by energy", self.energy), ("Filter by duration", self.effort)):
            widget.setAccessibleName(label)
            filters.addWidget(widget, int(widget is self.search))
        self.search.textChanged.connect(self.refresh)
        for field in (self.sort, self.energy, self.effort):
            field.currentIndexChanged.connect(self.refresh)
        main.addLayout(filters)
        self.stack = QStackedWidget()
        self.tasks = QListWidget(objectName="tasks")
        self.tasks.setAccessibleName("Tasks. Check an item to complete it. Enter opens details.")
        self.tasks.setAlternatingRowColors(True)
        self.tasks.itemChanged.connect(self.queue_check)
        self.tasks.currentItemChanged.connect(self.details)
        self.tasks.itemActivated.connect(lambda item: self.edit(self.task(item.data(ROLE))))
        self.tasks.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tasks.customContextMenuRequested.connect(self.task_menu)
        self.tasks.model().rowsMoved.connect(self.reordered)
        self.stack.addWidget(self.tasks)
        self.empty = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="empty")
        self.empty.setWordWrap(True)
        self.stack.addWidget(self.empty)
        main.addWidget(self.stack, 1)
        self.feedback = QLabel(objectName="feedback")
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.undo_button = button("Undo", self.undo)
        self.undo_button.setEnabled(False)
        self.snooze_button = button("Snooze reminder", self.snooze_alert)
        self.snooze_button.hide()
        self.timer_button = button("Focus timer", self.timer_dialog)
        footer = QHBoxLayout()
        footer.addWidget(self.feedback, 1)
        footer.addWidget(self.snooze_button)
        footer.addWidget(self.undo_button)
        footer.addWidget(self.timer_button)
        main.addLayout(footer)
        self.splitter.addWidget(center)

        self.detail = QFrame(objectName="sidebar")
        self.detail.setMinimumWidth(205)
        panel = QVBoxLayout(self.detail)
        self.detail_title = QLabel(objectName="detailTitle", wordWrap=True)
        self.detail_title.setTextFormat(Qt.TextFormat.PlainText)
        panel.addWidget(button("Hide details", self.hide_details))
        panel.addWidget(self.detail_title)
        self.detail_text = QLabel(wordWrap=True)
        self.detail_text.setTextFormat(Qt.TextFormat.PlainText)
        panel.addWidget(self.detail_text)
        self.step_list = QListWidget()
        self.step_list.setAccessibleName("Subtasks")
        self.step_list.itemChanged.connect(self.queue_step)
        panel.addWidget(self.step_list, 1)
        panel.addWidget(button("Edit details", self.edit_selected))
        self.detail_focus = button("Add to focus", self.toggle_focus)
        panel.addWidget(self.detail_focus)
        panel.addWidget(button("Task actions", self.selected_menu))
        self.splitter.addWidget(self.detail)
        self.detail.hide()
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([180, 675, 255])
        self.focus_timer = FocusTimer(self)
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("Daymark")
        tray_menu = QMenu(self)
        for name, action in (("Open Daymark", self.present), ("Add a task", lambda: self.present("add")),
                             ("View today's tasks", lambda: self.present("today")),
                             ("Start a focus timer", self.timer_dialog), ("Quit", self.quit)):
            tray_menu.addAction(name, action)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(lambda reason: self.present() if reason ==
                                    QSystemTrayIcon.ActivationReason.Trigger else None)
        self.shortcuts = [QShortcut(self) for _ in range(3)]
        for shortcut, action in zip(self.shortcuts, (self.quick.setFocus, self.search.setFocus, self.undo)):
            shortcut.activated.connect(action)
        self.apply_options()
        self.scheduler = Scheduler(self)
        self.scheduler.run()
        self.focus_timer.reload()

    def apply_options(self) -> None:
        palette = QPalette(self.system_palette)
        if self.options["theme"] != "System":
            dark = self.options["theme"] == "Dark"
            for role, light, night in (
                ("Window", "#f1f4f8", "#171d27"), ("WindowText", "#182232", "#e7eef9"),
                ("Base", "#ffffff", "#202938"), ("AlternateBase", "#f5f7fb", "#253143"),
                ("Text", "#182232", "#e7eef9"), ("Button", "#ffffff", "#253143"),
                ("ButtonText", "#182232", "#e7eef9"), ("Highlight", "#325b9d", "#365f9b"),
                ("HighlightedText", "#ffffff", "#ffffff"), ("PlaceholderText", "#596574", "#afbed0"),
                ("ToolTipBase", "#ffffff", "#253143"), ("ToolTipText", "#182232", "#e7eef9"),
            ):
                palette.setColor(getattr(QPalette.ColorRole, role), QColor(night if dark else light))
        QApplication.setPalette(palette)
        font = QFont(QApplication.font())
        font.setPointSize(self.options["font"])
        QApplication.setFont(font)
        self.setStyleSheet("""
            QFrame#sidebar { background: palette(base); border-radius: 14px; }
            QLabel#brand { font-size: 22pt; font-weight: 700; padding: 10px; }
            QLabel#heading { font-size: 28pt; font-weight: 700; }
            QLabel#detailTitle { font-size: 16pt; font-weight: 700; }
            QLabel#summary { background: palette(alternate-base); padding: 10px; border-radius: 8px; }
            QListWidget#navigation, QListWidget#tasks { border: 0; border-radius: 10px; outline: 0; }
            QListWidget#navigation::item { padding: 7px; border-radius: 6px; }
            QListWidget#tasks::item { padding: 10px; }
            QListWidget::item:selected { background: palette(highlight); color: palette(highlighted-text); }
            QLineEdit { padding: 6px; border-radius: 6px; border: 1px solid palette(mid); }
            QLineEdit:focus { border: 2px solid palette(highlight); padding: 5px; }
            QPushButton { padding: 5px 9px; }
        """)
        self.tray.setVisible(self.options["tray"] and QSystemTrayIcon.isSystemTrayAvailable())
        for key, shortcut in zip(("add_key", "search_key", "undo_key"), self.shortcuts):
            shortcut.setKey(QKeySequence(self.options[key]))

    def task(self, ident: int) -> dict | None:
        return self.store.task(ident)

    def selected(self) -> dict | None:
        item = self.tasks.currentItem()
        return self.task(item.data(ROLE)) if item else None

    def refresh(self, *_args) -> None:
        if self.rendering:
            return
        self.rendering = True
        try:
            self.render()
        finally:
            self.rendering = False
        self.details()

    def render(self) -> None:
        now = datetime.now()
        tasks = self.store.tasks()
        categories = self.store.categories()
        views = [(view, view) for view in VIEWS] + [
            (f"category:{ident}", name) for ident, (name, _) in categories.items()]
        names = dict(views)
        if self.view not in names:
            self.view = "All Tasks"
        self.nav.clear()
        for key, name in views:
            count = sum(visible(task, key, now) for task in tasks)
            item = QListWidgetItem(f"{name}   {count}", self.nav)
            item.setData(ROLE, key)
            if key.startswith("category:"):
                color = categories[int(key.split(":")[1])][1]
                swatch = QPixmap(10, 10)
                swatch.fill(QColor(color))
                item.setIcon(QIcon(swatch))
            if key == self.view:
                self.nav.setCurrentItem(item)
        self.date_label.setText(now.strftime("%A, %d %B"))
        self.heading.setText(names[self.view])
        self.summary.setVisible(self.options["summary"] and self.view in ("Focus", "Today"))
        if not self.summary.isHidden():
            self.summary.setText(self.summary_text(tasks))
        current = self.tasks.currentItem()
        selected = current.data(ROLE) if current else None
        self.tasks.clear()
        query = self.search.text().casefold().strip()
        time_filter = self.effort.currentData()
        energy = self.energy.currentData()
        shown = []
        for task in tasks:
            if not visible(task, self.view, now):
                continue
            searchable = " ".join([task["title"], task["description"], task["notes"], *task["tags"],
                                   *(step["title"] for step in task["subtasks"]),
                                   categories.get(task["category"], ("", ""))[0]])
            if query and not all(term in searchable.casefold() for term in query.split()):
                continue
            if energy and task["energy"] > energy:
                continue
            minutes = task["minutes"]
            if time_filter and (not minutes or (minutes <= 60 if time_filter < 0 else minutes > time_filter)):
                continue
            shown.append(task)
        order = self.sort.currentData()
        if self.view == "Completed" and order == "manual":
            shown.sort(key=lambda task: task["done"], reverse=True)
        elif order != "manual":
            shown.sort(key=lambda task: (task[order] or "9999", task["time"])
                       if order == "due" else task[order], reverse=order == "created")
        dark = QApplication.palette().color(QPalette.ColorRole.Base).lightness() < 128
        for task in shown:
            metadata = [PRIORITIES[task["priority"]]]
            if task["due"]:
                metadata.append(date.fromisoformat(task["due"]).strftime("%d %b") +
                                (" " + task["time"] if task["time"] else ""))
            if task["subtasks"]:
                metadata.append(f'{sum(x["done"] for x in task["subtasks"])}/{len(task["subtasks"])} steps')
            if task["done"]:
                metadata.append("Completed " + task["done"][:10])
            item = QListWidgetItem(task["title"].replace("\n", " ") + "\n" + "  ·  ".join(metadata), self.tasks)
            item.setData(ROLE, task["id"])
            item.setForeground(QColor(PALETTES[dark][task["priority"]]))
            item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsDragEnabled)
                          & ~Qt.ItemFlag.ItemIsDropEnabled)
            item.setCheckState(Qt.CheckState.Checked if task["done"] else Qt.CheckState.Unchecked)
            if task["id"] == selected:
                self.tasks.setCurrentItem(item)
        mode = self.tasks.DragDropMode.InternalMove if order == "manual" and self.view != "Completed" else self.tasks.DragDropMode.NoDragDrop
        self.tasks.setDragDropMode(mode)
        self.tasks.setDefaultDropAction(Qt.DropAction.MoveAction)
        hint = {"Today": "Nothing due today.", "Focus": "Choose up to three tasks using Add to focus.",
                "Completed": "Completed tasks will appear here.", "Overdue": "No overdue tasks.",
                "Upcoming": "Scheduled tasks will appear here.", "Inbox": "Your inbox is clear."}
        self.empty.setText("No tasks match these filters." if query or time_filter or energy else
                           hint.get(self.view, "Add a task to get started."))
        self.stack.setCurrentWidget(self.tasks if shown else self.empty)

    def hide_details(self) -> None:
        self.tasks.setCurrentRow(-1)
        self.tasks.setFocus()

    def details(self, *_args) -> None:
        if self.rendering:
            return
        task = self.selected()
        self.detail.setVisible(task is not None)
        if not task:
            return
        self.detail_title.setText(task["title"])
        self.detail_text.setText("\n\n".join(value for value in (
            task["description"][:400], task["notes"][:300], ", ".join(task["tags"]),
            (f'{ENERGIES[task["energy"]]} energy' if task["energy"] else ""),
            (f'{task["minutes"]} minutes' if task["minutes"] else ""),
        ) if value))
        self.step_list.blockSignals(True)
        self.step_list.clear()
        for step in task["subtasks"]:
            item = QListWidgetItem(step["title"], self.step_list)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if step["done"] else Qt.CheckState.Unchecked)
        self.step_list.blockSignals(False)
        self.detail_focus.setVisible(not bool(task["done"]))
        self.detail_focus.setText("Remove from focus" if task["focus"] == date.today().isoformat() else "Add to focus")

    def navigate(self, item, _previous) -> None:
        if item and not self.rendering:
            self.set_view(item.data(ROLE))

    def set_view(self, view: str) -> None:
        self.view = view
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.refresh()

    def present(self, command: str = "") -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if command == "add":
            self.quick.setFocus()
        elif command == "today":
            self.set_view("Today")

    def guarded(self, action):
        try:
            return action()
        except Exception as error:
            logging.exception("Daymark action failed")
            QMessageBox.warning(self, "Daymark", str(error))
            return None

    def changed(self, message: str = "", undo=None) -> None:
        if undo is not None:
            self.undo_action = undo
            self.undo_button.setEnabled(True)
        self.feedback.setText(message)
        self.scheduler.run()

    def quick_add(self) -> None:
        title = self.quick.text().strip()
        if not title:
            return
        draft = dict(title=title, priority=self.options["priority"], category=self.options["category"])
        if self.view == "Today":
            draft["due"] = date.today().isoformat()
        elif self.view.startswith("category:"):
            draft["category"] = int(self.view.split(":")[1])
        ident = self.guarded(lambda: self.store.save(draft))
        if ident:
            self.quick.clear()
            if self.view == "Focus":
                self.set_focus(self.task(ident))
            elif self.view in ("Completed", "Upcoming", "Overdue"):
                self.set_view("Inbox")
            self.changed("Task added.")
            self.quick.setFocus()

    def edit_selected(self) -> None:
        self.edit(self.selected())

    def edit(self, task: dict | None) -> None:
        if not task:
            return
        dialog = TaskForm(self, task, self.store.categories())
        if dialog.exec() and self.guarded(lambda: self.store.save(dialog.values())):
            self.changed("Task saved.")

    def queue_check(self, item) -> None:
        if not self.rendering:
            ident = item.data(ROLE)
            QTimer.singleShot(0, lambda: self.checked(ident))

    def checked(self, ident: int) -> None:
        task = self.task(ident)
        if task:
            self.guarded(lambda: self.reopen(task) if task["done"] else self.complete(task))

    def complete(self, task: dict) -> None:
        receipt = self.store.complete(task, datetime.now())
        self.changed("Task complete. Nice work." if self.options["feedback"] else "",
                     lambda: self.store.undo_completion(receipt))
        if self.options["feedback"]:
            effect = QGraphicsOpacityEffect(self.feedback)
            self.feedback.setGraphicsEffect(effect)
            self.animation = QPropertyAnimation(effect, b"opacity", self)
            self.animation.setDuration(210)
            self.animation.setStartValue(0.25)
            self.animation.setEndValue(1.0)
            self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            self.animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def reopen(self, task: dict) -> None:
        if task["repeat"]:
            QMessageBox.information(self, "Recurring task",
                                    "This occurrence is in your history. Use Undo immediately after completion, or duplicate it as a new task.")
            self.refresh()
            return
        self.store.save(dict(task, done=""))
        updated = self.task(task["id"])
        self.changed("Task reopened.", lambda: self.store.undo_update(task, updated))

    def queue_step(self, item) -> None:
        task = self.selected()
        if task:
            index = self.step_list.row(item)
            done = item.checkState() == Qt.CheckState.Checked
            QTimer.singleShot(0, lambda: self.check_step(task["id"], index, done))

    def check_step(self, ident: int, index: int, done: bool) -> None:
        task = self.task(ident)
        if task and index < len(task["subtasks"]):
            task["subtasks"][index]["done"] = done
            if self.guarded(lambda: self.store.save(task)):
                self.changed("Progress saved.")

    def undo(self) -> None:
        action = self.undo_action
        if action:
            def apply():
                message = "Change undone."
                try:
                    action()
                except UndoConflict as error:
                    message = str(error)
                self.undo_action = None
                self.undo_button.setEnabled(False)
                self.changed(message)
            self.guarded(apply)

    def reordered(self, *_args) -> None:
        if not self.rendering:
            ids = [self.tasks.item(i).data(ROLE) for i in range(self.tasks.count())]
            self.guarded(lambda: self.store.reorder(ids))

    def set_focus(self, task: dict) -> None:
        today = date.today().isoformat()
        removing = task["focus"] == today
        count = sum(t["focus"] == today and not t["done"] for t in self.store.tasks())
        if not removing and count >= self.options["focus_limit"]:
            self.feedback.setText("Your focus list is full. Choose a task to remove first.")
            return
        if self.guarded(lambda: self.store.save(dict(task, focus="" if removing else today))):
            self.changed("Removed from focus." if removing else "Added to today's focus.")

    def toggle_focus(self) -> None:
        task = self.selected()
        if task and not task["done"]:
            self.set_focus(task)

    def selected_menu(self) -> None:
        task = self.selected()
        if task:
            self.build_task_menu(task).exec(self.detail.mapToGlobal(self.detail.rect().center()))

    def task_menu(self, point) -> None:
        item = self.tasks.itemAt(point)
        if item:
            self.tasks.setCurrentItem(item)
            self.build_task_menu(self.selected()).exec(self.tasks.viewport().mapToGlobal(point))

    def build_task_menu(self, task: dict) -> QMenu:
        menu = QMenu(self)
        menu.addAction("Edit details", lambda: self.edit(task))
        menu.addAction("Duplicate", lambda: self.guarded(lambda: self.duplicate(task)))
        if not task["done"]:
            menu.addAction("Add or remove focus", lambda: self.set_focus(task))
            label = "Postpone one day" if task["due"] > date.today().isoformat() else "Move to tomorrow"
            menu.addAction(label, lambda: self.guarded(lambda: self.postpone(task)))
            menu.addAction("Snooze reminder", lambda: self.guarded(lambda: self.snooze(task)))
            menu.addAction("Start focus timer", lambda: self.timer_dialog(task))
        menu.addAction("Delete", lambda: self.guarded(lambda: self.delete(task)))
        return menu

    def duplicate(self, task: dict) -> None:
        clone = {key: value for key, value in task.items() if key not in ("id", "created")}
        self.store.save(dict(clone, title=task["title"] + " (copy)", done="", focus="", snooze="",
                             notified="", postponed=0, subtasks=[dict(x, done=False) for x in task["subtasks"]]))
        self.changed("Task duplicated.")

    def delete(self, task: dict) -> None:
        self.store.delete(task["id"])
        self.changed("Task deleted.", lambda: self.store.restore_task(task))

    def postpone(self, task: dict) -> None:
        base = max(date.today(), date.fromisoformat(task["due"])) if task["due"] else date.today()
        due = (base + timedelta(days=1)).isoformat()
        self.store.save(dict(task, due=due, anchor=0, notified="", snooze="", postponed=task["postponed"]+1))
        updated = self.task(task["id"])
        self.changed(f"Rescheduled for {base + timedelta(days=1):%d %b}.",
                     lambda: self.store.undo_update(task, updated))

    def snooze(self, task: dict) -> None:
        if not task["due"]:
            self.feedback.setText("Schedule the task before setting a reminder.")
            return
        until = datetime.now() + timedelta(minutes=self.options["snooze"])
        self.store.save(dict(task, reminder=True, snooze=until.isoformat()))
        if self.alert_task == task["id"]:
            self.snooze_button.hide()
        self.changed(f'Reminder snoozed until {until:%H:%M}.')

    def snooze_alert(self) -> None:
        task = self.task(self.alert_task)
        if task and not task["done"]:
            self.guarded(lambda: self.snooze(task))
        else:
            self.snooze_button.hide()

    def show_reminder(self, task: dict) -> None:
        self.alert_task = task["id"]
        self.feedback.setText("Reminder · " + task["title"])
        self.snooze_button.show()

    def choose(self) -> None:
        effort = self.effort.currentData()
        candidates = [t for t in self.store.tasks() if not effort or t["minutes"] and (
            t["minutes"] > 60 if effort < 0 else t["minutes"] <= effort)]
        result = recommendation(candidates, self.energy.currentData(), date.today())
        if not result:
            self.feedback.setText("No unfinished task matches the selected duration.")
            return
        task, reason = result
        box = QMessageBox(QMessageBox.Icon.Information, "What should I do next?", "", parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(task["title"])
        box.setInformativeText(reason)
        open_button = box.addButton("Open task", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() == open_button:
            self.edit(task)

    def summary_text(self, tasks: list[dict]) -> str:
        today = date.today().isoformat()
        finished = [t for t in tasks if t["done"].startswith(today)]
        progress = [step for t in tasks if not t["done"] for step in t["subtasks"]]
        return (f'{len(finished)} completed today  ·  {sum(t["focus"] == today for t in finished)} focus tasks done'
                f'  ·  {self.store.focus_seconds(today) // 60} min focused'
                f'  ·  {sum(step["done"] for step in progress)}/{len(progress)} active steps done')

    def show_summary(self) -> None:
        QMessageBox.information(self, "Daily summary", self.summary_text(self.store.tasks()))

    def timer_dialog(self, task=None) -> None:
        self.present()
        self.focus_timer.open_for(task if isinstance(task, dict) else self.selected())

    def category_menu(self, point) -> None:
        item = self.nav.itemAt(point)
        if not item or not item.data(ROLE).startswith("category:"):
            return
        ident = int(item.data(ROLE).split(":")[1])
        menu = QMenu(self)
        menu.addAction("Rename or change colour", lambda: self.add_category(ident))
        menu.addAction("Delete category", lambda: self.delete_category(ident))
        menu.exec(self.nav.viewport().mapToGlobal(point))

    def add_category(self, ident=None) -> None:
        ident = ident if type(ident) is int else None
        name, color = self.store.categories().get(ident, ("", "#5274c6"))
        name, ok = QInputDialog.getText(self, "Category", "Name", text=name)
        if ok and name.strip():
            chosen = QColorDialog.getColor(QColor(color), self, "Category colour")
            if chosen.isValid() and self.guarded(lambda: self.store.category(name, chosen.name(), ident)):
                self.changed("Category saved.")

    def delete_category(self, ident: int) -> None:
        if QMessageBox.question(self, "Delete category?", "Tasks in this category will become uncategorised.") == QMessageBox.StandardButton.Yes:
            def remove():
                self.store.delete_category(ident)
                self.changed("Category deleted.")
            self.guarded(remove)

    def edit_settings(self) -> None:
        dialog = SettingsForm(self, self.options, self.store.categories())
        if dialog.exec():
            def apply():
                values = dialog.values()
                if not values["backup_location"] or not Path(values["backup_location"]).expanduser().is_absolute():
                    raise ValueError("Enter an absolute backup folder.")
                if values["autostart"] != desktop.AUTOSTART.exists():
                    desktop.autostart(values["autostart"])
                new_options = self.options | values
                desktop.save_settings(new_options)
                self.options = new_options
                self.apply_options()
                self.changed("Settings saved.")
            self.guarded(apply)

    def backups(self) -> None:
        days = self.options["backup_days"]
        if not days:
            return
        folder = Path(self.options["backup_location"]).expanduser()
        snapshots = sorted(folder.glob("daymark-auto-*.sqlite3"))
        now = datetime.now()
        if snapshots and now.timestamp() - snapshots[-1].stat().st_mtime < days * 86400:
            return
        self.store.backup(folder / f'daymark-auto-{now:%Y%m%d-%H%M%S-%f}.sqlite3')
        for path in snapshots[:-6]:
            path.unlink()

    def manual_backup(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, "Create backup", "daymark-backup.sqlite3", "SQLite (*.sqlite3)")
        if filename:
            def save():
                self.store.backup(Path(filename))
                self.feedback.setText("Backup saved.")
            self.guarded(save)

    def restore_backup(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Restore backup", filter="SQLite (*.sqlite3);;All files (*)")
        if filename and QMessageBox.question(
            self, "Replace current Daymark data?",
            "This replaces tasks, categories and focus history. Daymark saves a recovery copy first.",
        ) == QMessageBox.StandardButton.Yes:
            def restore():
                safety = desktop.DATA / "recovery" / f'pre-restore-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3'
                self.store.restore(Path(filename), safety)
                self.focus_timer.reload()
                self.undo_action = None
                self.undo_button.setEnabled(False)
                self.changed(f"Backup restored. Recovery copy: {safety}")
            self.guarded(restore)

    def import_tasks(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Import tasks", filter="Daymark JSON (*.json)")
        if filename and QMessageBox.question(
            self, "Append imported tasks?", "Import creates new task records, including duplicates if already present.",
        ) == QMessageBox.StandardButton.Yes:
            self.guarded(lambda: self.changed(f"Imported {self.store.import_json(Path(filename))} tasks."))

    def export(self, csv_format: bool) -> None:
        suffix = "csv" if csv_format else "json"
        filename, _ = QFileDialog.getSaveFileName(self, "Export tasks", "daymark." + suffix, f"*.{suffix}")
        if filename:
            def write():
                self.store.export(Path(filename), csv_format)
                self.feedback.setText("Export saved.")
            self.guarded(write)

    def save_window(self) -> None:
        self.options.update(geometry=bytes(self.saveGeometry().toBase64()).decode(), sort=self.sort.currentData())
        desktop.save_settings(self.options)

    def closeEvent(self, event) -> None:
        self.guarded(self.save_window)
        if not self.leaving and self.options["close_tray"] and self.tray.isVisible():
            event.ignore()
            self.hide()
        else:
            QApplication.quit()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange and self.isMinimized() and hasattr(self, "tray") and self.tray.isVisible():
            self.hide()

    def quit(self) -> None:
        self.leaving = True
        self.close()
