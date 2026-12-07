# Daymark

Daymark is an offline personal task manager for KDE Plasma. It uses native Qt 6 widgets, Python and SQLite. It opens to Today by default and can stay in the tray for reminders.

## Install and use

### User-local Linux archive

Extract `daymark-1.0.0-linux.tar.gz`, enter the extracted folder and run `./install.sh`. This installs Daymark, its bookmark icon, the Plasma launcher and the **Add a task** launcher action in your account. It enables XDG autostart on first install. Daymark uses the system Python, PySide6 (`pyside6` on Manjaro) and `notify-send` (`libnotify`).

To update, quit Daymark, extract the new archive and run `./install.sh update` from that copy. Run `./install.sh uninstall` from an extracted archive to remove the program and launcher. The database, backups, settings and logs are preserved.

### Manjaro or Arch package

Install `daymark-1.0.0-1-any.pkg.tar.zst` with `sudo pacman -U daymark-1.0.0-1-any.pkg.tar.zst`. Remove it with `sudo pacman -R daymark`. Enable login startup from Daymark’s **Settings** after installing. If switching from the user-local installation, quit Daymark and uninstall the user-local copy first so its launcher and icon do not shadow the packaged versions. Both formats use the same XDG task database.

Open **Daymark** from Plasma’s application menu. Set the startup view and login launch preference under **Settings**.

- Type a title and press Enter. In Today it’s due today, in a category it inherits that category, and in Focus it joins today’s selection if there’s room. Use Inbox or All Tasks for an unscheduled task.
- Select a task to show its details and check off subtasks. Double-click or press Enter on the task to edit it. Use **Task actions** or the right-click menu to duplicate, postpone, snooze, start a linked timer, or delete.
- Choose **Manual** sorting to drag items into order. In a filtered view, reordering only rearranges the positions of the visible tasks.
- Check a task to complete it. The footer’s **Undo** button reverses the latest undoable action. If a task that Undo would change has been edited since, that Undo expires and the later edit is kept. Use **Completed** to search history.
- Recurring tasks keep one open occurrence. Completing an overdue scheduled recurrence advances to the first future slot in its series. Completion-based recurrence counts from the date you finish. A day-31 monthly series can fall on February’s last day and return to the 31st in March.
- Add up to three unfinished tasks to today’s Focus view. The energy filter shows tasks within your available energy, including tasks with no estimate. The duration filter uses tasks with estimates.
- **What should I do next?** ranks unfinished tasks using priority, a deadline within seven days, estimated minutes, energy fit, and up to three prior postponements. Ties favour the earliest task ID. The suggestion shows contributing factors and its score.
- Reminders use the task’s due time or the date-only reminder time from Settings. Missed reminders are delivered when Daymark next runs. Snooze directly from a KDE notification, from the task’s action menu, or from the footer for the latest reminder.
- Focus timers keep their state across app restarts. A paused timer stays paused. A running timer advances through elapsed time, including while Daymark is closed. Use **End session** to finish early and save the elapsed focus time.
- Use **Menu** to create or restore SQLite backups and export JSON or CSV. JSON imports append records. Restore asks before replacing the database and saves a separate recovery copy.

## Wayland and KDE shortcuts

In Plasma **System Settings → Keyboard → Shortcuts**, add an application shortcut for Daymark, or use **Add New → Command or Script** with the full path to the installed launcher (`~/.local/bin/daymark` for a user-local install, or `/usr/bin/daymark` for the system package) and append `--add` for quick capture. KDE handles the keybinding under Wayland. The wrapper forwards the activation to an existing instance. Some Plasma versions have a custom-command registration issue. The Daymark launcher also exposes an **Add a task** desktop action. [KDE shortcut discussion](https://discuss.kde.org/t/personalized-keyboard-shortcuts-gone-after-update-to-plasma-6-how-to-put-them-back/13126), [Plasma custom shortcut bug report](https://mid.mail-archive.com/kde-bugs-dist%40kde.org/msg1229001.html)

Wayland gives the compositor control over window placement and focus. Daymark restores its saved geometry through Qt. If Plasma prevents an existing window from taking focus, open it from the tray or task manager.

## Data and troubleshooting

| Location | Content |
| --- | --- |
| `$XDG_DATA_HOME/daymark` | SQLite database, default backups and pre-restore recovery copies |
| `$XDG_CONFIG_HOME/daymark` | Settings and window geometry |
| `$XDG_STATE_HOME/daymark` | Rotating logs |
| `$XDG_DATA_HOME/daymark-app` | Installed releases |

The XDG defaults are `~/.local/share`, `~/.config` and `~/.local/state`. Automatic backups keep seven snapshots. An import or restore error is shown in the app and logged. For missing notifications, check Daymark’s notification setting, KDE’s Do Not Disturb mode and that `notify-send` is available. Reminders require Daymark to be running. For a launch problem, check the rotating log and run `~/.local/bin/daymark` in a terminal inside Plasma.

## Development

Run `python -m daymark` from this directory. Use isolated XDG config, data, state and runtime directories for manual testing. The normal entry point uses a per-session Unix socket, so a sandbox that denies socket creation may block full startup. Tests use temporary databases and the Qt offscreen platform.

```sh
python -m unittest discover -s tests -v
```

To rebuild the archives on Arch or Manjaro, run `tools/package.sh` with `makepkg`, `fakeroot`, and the application dependencies installed. The release archives and SHA-256 checksums are written to `dist/`.

For a KDE smoke test, run `QT_QPA_PLATFORM=wayland python tools/probe_plasma.py` inside Plasma. It uses a disposable database and sends one desktop notification.

See [AGENTS.md](AGENTS.md) for the architecture and maintenance workflow, and [ROADMAP.md](ROADMAP.md) for release checks.
