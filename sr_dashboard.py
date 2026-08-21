from __future__ import annotations

from collections import deque
from datetime import datetime
import sys

try:
    from rich.console import Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn
    from rich.table import Table
except Exception:  # pragma: no cover
    Group = Live = Panel = Progress = SpinnerColumn = BarColumn = TaskProgressColumn = TextColumn = Table = None


class Dashboard:
    def __init__(self, total: int, title: str, enabled: bool = True):
        self.total = total
        self.title = title
        self.enabled = enabled and Live is not None
        self.current = "-"
        self.done = 0
        self.ok = 0
        self.fail = 0
        self._events = deque(maxlen=8)

        self._live = None
        self._progress = None
        self._task_id = None

    def start(self) -> None:
        if not self.enabled:
            self.emit(f"{self.title} | threads: {self.total}")
            return

        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("[bold cyan]{task.description}"),
            BarColumn(bar_width=30),
            TaskProgressColumn(),
            TextColumn("[dim]{task.completed}/{task.total}"),
        )
        self._task_id = self._progress.add_task("threads", total=max(self.total, 1), completed=0)
        self._live = Live(self._render(), refresh_per_second=8, transient=False)
        self._live.start()

    def stop(self) -> None:
        if self._live:
            self._live.stop()
            self._live = None

    def emit(self, msg: str) -> None:
        stamp = datetime.utcnow().strftime("%H:%M:%S")
        self._events.append(f"[{stamp}] {msg}")
        if self.enabled and self._live:
            self._live.update(self._render())
        else:
            print(msg, file=sys.stderr)

    def thread_start(self, index: int, total: int, target: str) -> None:
        self.current = f"[{index}/{total}] {target}"
        self.emit(f"start {self.current}")

    def thread_done(self, success: bool, msg: str = "") -> None:
        self.done += 1
        if success:
            self.ok += 1
        else:
            self.fail += 1
        if self._progress and self._task_id is not None:
            self._progress.advance(self._task_id, 1)
        if msg:
            self.emit(msg)
        if self.enabled and self._live:
            self._live.update(self._render())

    def _render(self):
        stats = Table.grid(padding=(0, 2))
        stats.add_column(style="bold")
        stats.add_column()
        stats.add_row("Run", self.title)
        stats.add_row("Current", self.current)
        stats.add_row("Done", str(self.done))
        stats.add_row("Success", str(self.ok))
        stats.add_row("Failed", str(self.fail))

        events = "\n".join(self._events) if self._events else "(no events yet)"
        return Group(
            Panel(stats, title="Status", border_style="cyan"),
            self._progress,
            Panel(events, title="Recent Logs", border_style="blue"),
        )
