# Build: 1
"""Shared safety steps for the dev scripts that rewrite the real save.

make_max_save.py, fill_inventory.py and fill_roster.py all write
~/.gladiator_idle_save.json. Two things must happen before any of them does:

* The game must not be running. Its in-memory state overwrites any external
  write on the next autosave, the edit "does not work", and the script gets
  run again — see CLAUDE.md. close_running_game() is the CLAUDE.md recipe.
* The current save must be backed up under a name nothing will reuse. A fixed
  backup name means the second run backs up the first run's output over the
  only copy of the real progress.
"""
import os
import shutil
import signal
import subprocess
import time

SAVE_PATH = os.path.join(os.path.expanduser("~"), ".gladiator_idle_save.json")
# The save rotation keeps the previous good save here (engine persistence).
SAVE_BACKUP_SUFFIX = ".bak"

# A process is the game when a Python interpreter runs main.py of this
# project (the same filter as the CLAUDE.md recipe). Test runners and this
# script's own interpreter run no main.py and are never matched; neither is a
# shell or an editor that merely mentions the file.
PROJECT_MARKER = "gladiator-idle-manager"
ENTRY_POINT = "main.py"
PYTHON_EXE_PREFIX = "python"
# CLAUDE.md: the game usually runs as Windows python.exe, reachable from WSL
# through the interop executables.
POWERSHELL_EXES = ("pwsh.exe", "powershell.exe")
KILL_GAME_PS = (
    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
    "Where-Object { $_.CommandLine -like '*gladiator-idle-manager*' -and "
    "$_.CommandLine -like '*main.py*' } | ForEach-Object { "
    "Stop-Process -Id $_.ProcessId -Force; 'Killed PID ' + $_.ProcessId }"
)
POWERSHELL_TIMEOUT_S = 30
PROC_DIR = "/proc"
BACKUP_STAMP = "%Y%m%d-%H%M%S"


def _kill_windows_game():
    exe = next((shutil.which(name) for name in POWERSHELL_EXES
                if shutil.which(name)), None)
    if exe is None:
        return
    try:
        result = subprocess.run(
            [exe, "-NoProfile", "-Command", KILL_GAME_PS],
            capture_output=True, text=True, timeout=POWERSHELL_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[guard] could not query Windows processes: {exc}")
        return
    for line in result.stdout.splitlines():
        if line.strip():
            print(f"[guard] {line.strip()}")


def is_game_process(argv, cwd=""):
    """True for a Python interpreter running this project's main.py."""
    if not argv or not os.path.basename(argv[0]).startswith(PYTHON_EXE_PREFIX):
        return False
    scripts = [arg for arg in argv[1:]
               if os.path.basename(arg) == ENTRY_POINT]
    return any(PROJECT_MARKER in os.path.join(cwd, arg) for arg in scripts)


def _kill_posix_game():
    if not os.path.isdir(PROC_DIR):
        return
    for pid in os.listdir(PROC_DIR):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        proc = os.path.join(PROC_DIR, pid)
        try:
            with open(os.path.join(proc, "cmdline"), "rb") as handle:
                argv = [arg.decode("utf-8", "replace")
                        for arg in handle.read().split(b"\0") if arg]
            cwd = os.readlink(os.path.join(proc, "cwd"))
        except OSError:
            continue    # the process ended, or it is not ours to read
        if is_game_process(argv, cwd):
            try:
                os.kill(int(pid), signal.SIGKILL)
                print(f"[guard] Killed PID {pid}")
            except OSError as exc:
                print(f"[guard] could not stop PID {pid}: {exc}")


def close_running_game():
    """Stop a running game before its autosave clobbers this script's write.

    Idempotent: with no game running nothing is printed and nothing happens.
    """
    _kill_windows_game()
    _kill_posix_game()


def backup_save(path, label):
    """Copy path to a new, never-reused backup name and return that name.

    <path>.<label>.<timestamp>, with a counter if that already exists — so a
    re-run can never back up its own output over the original. None when
    there is nothing at path.
    """
    if not os.path.exists(path):
        return None
    stem = f"{path}.{label}.{time.strftime(BACKUP_STAMP)}"
    target, attempt = stem, 1
    while os.path.exists(target):
        attempt += 1
        target = f"{stem}.{attempt}"
    shutil.copy2(path, target)
    print(f"[backup] {path} -> {target}")
    return target


def prepare_save_write(label):
    """The first step of every save-writing script: close the game, then back
    up the save and its .bak. Returns the save path."""
    close_running_game()
    for path in (SAVE_PATH, SAVE_PATH + SAVE_BACKUP_SUFFIX):
        backup_save(path, label)
    return SAVE_PATH
