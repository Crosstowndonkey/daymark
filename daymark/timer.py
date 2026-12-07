"""Task-linked focus sessions with transactional restart recovery."""
import math
import time
from datetime import date, datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QFormLayout, QLabel, QPushButton

from .desktop import notify
from .forms import combo, row, spin


class FocusTimer(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Focus timer")
        self.resize(390, 230)
        self.state = None
        self.task_id = None
        self.deadline = None
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)
        self.preset = combo([(f"{n} minutes", n) for n in (5, 15, 25)] + [("Custom", 0)])
        self.custom = spin(1, 180, 25, " min")
        self.preset.currentIndexChanged.connect(lambda: self.custom.setEnabled(not self.preset.currentData()))
        self.breaks = spin(0, 60, 5, " min")
        self.breaks.setSpecialValueText("Off")
        self.task = QLabel(wordWrap=True)
        self.task.setTextFormat(Qt.TextFormat.PlainText)
        self.clock = QLabel("Ready", alignment=Qt.AlignmentFlag.AlignCenter)
        self.clock.setStyleSheet("font-size: 26pt; font-weight: bold")
        self.start_button = QPushButton("Start")
        self.start_button.clicked.connect(lambda: self.window.guarded(self.toggle))
        self.stop_button = QPushButton("End session")
        self.stop_button.clicked.connect(lambda: self.window.guarded(self.stop))
        self.stop_button.setEnabled(False)
        form = QFormLayout(self)
        form.addRow("Task", self.task)
        form.addRow("Duration", row(self.preset, self.custom))
        form.addRow("Break", self.breaks)
        form.addRow(self.clock)
        form.addRow(row(self.start_button, self.stop_button))

    @staticmethod
    def now() -> float:
        return time.time()

    @staticmethod
    def boot_now() -> float:
        return time.clock_gettime(time.CLOCK_BOOTTIME)

    def reload(self) -> None:
        self.use_state(self.window.store.active_timer())
        if self.state and self.deadline is not None:
            self.tick()

    def use_state(self, state: dict | None) -> None:
        self.state = state
        self.deadline = None
        if state and state["ends"] is not None:
            left = min(state["left"], max(0, state["ends"] - self.now()))
            self.deadline = self.boot_now() + left
            self.timer.start()
        else:
            self.timer.stop()
        if state:
            self.task.setText(state["title"])
        self.start_button.setText("Pause" if self.deadline is not None else "Resume" if state else "Start")
        self.stop_button.setEnabled(state is not None)
        self.preset.setEnabled(state is None)
        self.custom.setEnabled(state is None and not self.preset.currentData())
        self.breaks.setEnabled(state is None)
        self.render()

    def open_for(self, task: dict | None) -> None:
        if self.state is None:
            self.task_id = task["id"] if task else None
            self.task.setText(task["title"] if task else "General focus")
            default = self.window.options["timer"]
            self.preset.setCurrentIndex(self.preset.findData(default if default in (5, 15, 25) else 0))
            self.custom.setValue(default)
            self.custom.setEnabled(not self.preset.currentData())
            self.breaks.setValue(self.window.options["breaks"])
        self.show()
        self.raise_()

    def remaining(self) -> float:
        if self.state is None:
            return 0
        if self.deadline is None:
            return self.state["left"]
        return max(0, self.deadline - self.boot_now())

    def update_state(self, state: dict | None, session: tuple[str, int, int | None] | None = None) -> None:
        self.window.store.save_timer(state, session)
        self.use_state(state)
        if session:
            self.window.refresh()

    def toggle(self) -> None:
        if self.deadline is not None:
            left = self.remaining()
            if left:
                self.update_state(dict(self.state, left=left, ends=None))
            else:
                self.finish()
            return
        if self.state:
            state = self.state
        else:
            minutes = self.preset.currentData() or self.custom.value()
            state = dict(phase="Focus", total=minutes * 60, left=minutes * 60,
                         task_id=self.task_id, title=self.task.text(), break_seconds=self.breaks.value() * 60)
        self.update_state(dict(state, ends=self.now() + state["left"]))

    def render(self) -> None:
        if self.state is None:
            self.clock.setText("Ready")
            self.window.timer_button.setText("Focus timer")
            return
        seconds = math.ceil(self.remaining())
        display = f'{self.state["phase"]} · {seconds // 60:02}:{seconds % 60:02}'
        self.clock.setText(display)
        self.window.timer_button.setText(display)

    def tick(self) -> None:
        if self.deadline is None:
            return
        if self.remaining():
            self.render()
        else:
            self.timer.stop()
            self.window.guarded(self.finish)
            if self.deadline is not None and not self.timer.isActive():
                self.timer.start(5000)

    def session(self, left: float, ended: date) -> tuple[str, int, int | None] | None:
        if self.state["phase"] == "Focus":
            seconds = int(self.state["total"] - left)
            if seconds:
                return ended.isoformat(), seconds, self.state["task_id"]
        return None

    def finish(self) -> None:
        state = self.state
        phase = state["phase"]
        ended = datetime.fromtimestamp(state["ends"])
        session = self.session(0, ended.date())
        duration = state["break_seconds"] if phase == "Focus" else 0
        elapsed = max(0, self.now() - state["ends"])
        if duration > elapsed:
            self.update_state(dict(state, phase="Break", total=duration, left=duration - elapsed,
                                   ends=state["ends"] + duration), session)
        else:
            self.update_state(None, session)
        if self.window.options["notifications"]:
            notify("Daymark focus timer", phase + " session finished.")

    def stop(self) -> None:
        if self.state:
            self.update_state(None, self.session(self.remaining(), date.today()))
