# Maintaining Daymark

Daymark is a standalone Git project. Keep personal databases, settings, logs and desktop files out of Git. Use the developer as the sole author when commits are authorized.

## Architecture

- `daymark/model.py` contains date rules, view predicates, and deterministic recommendation scoring.
- `daymark/store.py` owns SQLite writes, schema migrations, recurrence transactions and interchange. The task body is a validated JSON record in SQLite. IDs and manual positions are separate columns.
- `daymark/desktop.py` owns XDG settings, notifications and scheduling. It uses a single-shot timer and refreshes on logind wake.
- `daymark/window.py` builds the main Qt window and coordinates task actions. `daymark/forms.py` holds native editing dialogs. `daymark/timer.py` holds the focus timer.
- `daymark/__main__.py` configures logging, opens the database and owns the QLockFile and local activation socket.
- `install.sh` installs a versioned user-local copy and generates XDG desktop entries.

## Changes

Add or update tests for rule changes and migrations. Exercise the normal Qt entry points for UI regressions. For settings or storage changes, test fresh installs and existing data. Migrations should be transactional and preserve older data. Protect restore with a validated SQLite snapshot and a pre-restore recovery copy. JSON import appends, with one transaction for the full file. Keep task content local and avoid logging titles or notes.

Use local calendar dates for scheduling and logged focus summaries. Use a boot-time clock for live countdowns, and preserve the wall-clock deadline in SQLite for recovery. Record time and advance the timer together so a restart cannot double-record a completed session. Verify timed boundaries and restarts separately. Use a scratch XDG profile and a separate runtime directory to avoid forwarding commands to the real session during tests.

Run `python -m unittest discover -s tests -v` and `bash -n install.sh` before deploying. For release verification, check a real Plasma launch, tray availability, activation, launcher paths and autostart settings. Get authorization before sending live desktop input.
