"""Date rules and deterministic task selection."""
import calendar
from datetime import date, datetime, timedelta

PRIORITIES = ("Urgent", "High", "Normal", "Low")
ENERGIES = ("Any", "Low", "Moderate", "High")
CATEGORIES = dict(zip(
    ("Personal", "Household", "Health", "Game Development", "Programming",
     "Streaming", "Administration", "Miscellaneous"),
    ("#7464be", "#38866e", "#bd5572", "#5274c6", "#346f8c", "#a25cb2", "#9a6733", "#747986"),
))
DEFAULT = dict(description="", notes="", category=None, tags=[], subtasks=[], priority=2,
               due="", time="", energy=0, minutes=0, repeat=0, unit="days", basis="scheduled",
               anchor=0, reminder=False, snooze="", notified="", postponed=0, focus="", done="")


def next_due(task: dict, today: date) -> str:
    """Advance one series, skipping missed slots and preserving monthly anchors."""
    scheduled = task["basis"] == "scheduled" and bool(task["due"])
    start = date.fromisoformat(task["due"]) if scheduled else today
    interval = task["repeat"]
    unit = task["unit"]
    if unit != "months":
        days = interval * (7 if unit == "weeks" else 1)
        steps = max(1, (today - start).days // days + 1)
        return (start + timedelta(days=steps * days)).isoformat()
    anchor = (task["anchor"] or start.day) if scheduled else start.day
    months = start.year * 12 + start.month - 1
    steps = max(1, ((today.year - start.year) * 12 + today.month - start.month) // interval)
    while True:
        year, month = divmod(months + steps * interval, 12)
        value = date(year, month + 1, min(anchor, calendar.monthrange(year, month + 1)[1]))
        if value > today:
            return value.isoformat()
        steps += 1


def visible(task: dict, view: str, now: datetime) -> bool:
    today = now.date().isoformat()
    if view == "Completed":
        return bool(task["done"])
    if task["done"]:
        return False
    due = task["due"]
    return {
        "Today": due == today,
        "Upcoming": due > today,
        "Overdue": bool(due) and (due < today or due == today and bool(task["time"])
                                 and task["time"] < now.strftime("%H:%M")),
        "Focus": task["focus"] == today,
        "Inbox": not due or task["category"] is None,
        "All Tasks": True,
    }.get(view, view == f'category:{task["category"]}')


def recommendation(tasks: list[dict], energy: int, today: date) -> tuple[dict, str] | None:
    ranked = []
    for task in tasks:
        if task["done"]:
            continue
        reasons = {PRIORITIES[task["priority"]] + " priority": (3 - task["priority"]) * 12}
        if task["due"]:
            days = (date.fromisoformat(task["due"]) - today).days
            if days <= 7:
                reasons["deadline nearby or passed"] = 28 - max(0, days) * 3
        if task["minutes"]:
            reasons["shorter estimated effort"] = max(0, 14 - task["minutes"] // 5)
        if energy and task["energy"]:
            reasons["fits your energy"] = 16 if task["energy"] <= energy else -35
        if task["postponed"]:
            reasons["previously postponed"] = min(15, task["postponed"] * 5)
        ranked.append((sum(reasons.values()), -task["id"], task,
                       ", ".join(key for key, value in reasons.items() if value > 0)))
    if not ranked:
        return None
    score, _, task, reason = max(ranked)
    return task, f"{reason.capitalize() or 'Earliest added among equal choices'} · {score} points"
