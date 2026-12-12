"""Safe, read-only command execution.

Defence in depth:
  1. The LLM never supplies a command string - it only picks a tool NAME.
  2. Tool code may only run commands whose FULL argument list appears in
     ALLOWED_COMMANDS (exact match, so no flag smuggling).
  3. subprocess is used with shell=False (no ;, &&, |, $() interpretation),
     a minimal environment, a timeout and no stdin.
  4. Root is never used for the whole app. Only `dmidecode -t memory` is
     elevated, via `sudo -n` and a one-line sudoers rule (see README).
"""
import os
import shutil
import subprocess

# binary name -> list of complete argument lists that may be executed
ALLOWED_COMMANDS = {
    "lscpu": [[]],
    "lsblk": [["-J", "-b", "-d", "-o", "NAME,SIZE,TYPE,MODEL,ROTA,TRAN"]],
    "lspci": [[]],
    "dmidecode": [["-t", "memory"]],
    "nvidia-smi": [["--query-gpu=name,memory.total,driver_version",
                    "--format=csv,noheader"]],
}
ROOT_COMMANDS = {"dmidecode"}

_EXTRA_DIRS = ("/usr/sbin", "/sbin", "/usr/bin", "/bin")
_SAFE_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"}
_PERMISSION_HINTS = (
    "password is required", "a terminal is required", "not allowed",
    "may not run sudo", "permission denied", "operation not permitted",
)


class CommandError(Exception):
    """kind: not_allowed | missing | permission_denied | timeout | failed"""

    def __init__(self, kind: str, message: str = ""):
        super().__init__(f"{kind}: {message}" if message else kind)
        self.kind = kind


def find_binary(name: str):
    """Locate a binary, also looking in sbin dirs that normal users often lack in PATH."""
    path = shutil.which(name)
    if path:
        return path
    for d in _EXTRA_DIRS:
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def run_allowed(name: str, args: list, timeout: int = 5) -> str:
    """Run an allow-listed command and return stdout, or raise CommandError."""
    if args not in ALLOWED_COMMANDS.get(name, []):
        raise CommandError("not_allowed", f"{name} {args} is not on the allow-list")

    path = find_binary(name)
    if not path:
        raise CommandError("missing", f"'{name}' is not installed")

    argv = [path, *args]
    if name in ROOT_COMMANDS and os.geteuid() != 0:
        sudo = shutil.which("sudo")
        if not sudo:
            raise CommandError("permission_denied", "needs root and sudo is not installed")
        argv = [sudo, "-n", *argv]  # -n: never prompt, fail instead

    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout,
            env=_SAFE_ENV, shell=False, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise CommandError("timeout", f"{name} exceeded {timeout}s")

    if proc.returncode != 0:
        err = (proc.stderr or "").strip()
        if any(h in err.lower() for h in _PERMISSION_HINTS):
            raise CommandError("permission_denied", err[:200])
        raise CommandError("failed", err[:200] or f"exit code {proc.returncode}")
    return proc.stdout
