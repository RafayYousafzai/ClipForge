"""Local maintenance commands used by the ClipForge launcher."""
import fcntl
import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LABEL = "com.clipforge.server"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "clip"


def file_id(p: Path) -> str:
    h = hashlib.sha1()
    h.update(str(p.stat().st_size).encode())
    with p.open("rb") as f:
        h.update(f.read(4 * 1024 * 1024))
    return h.hexdigest()[:12]


def remove_job_files(root: Path, job_id: str, cache: str | None) -> None:
    if job_id == "web-jobs" or not re.fullmatch(r"[a-zA-Z0-9_-]+", job_id):
        raise ValueError("Invalid job ID")
    directories = ["output", "render/public/jobs", "work", "work/web-jobs", "input/uploads"]
    for directory in directories:
        parent = root / directory
        if parent.resolve() != root.resolve() / directory:
            raise OSError(f"Unexpected directory link: {parent}")
    if cache and re.fullmatch(r"[a-z0-9-]+-[0-9a-f]{12}", cache):
        for directory in ("work", "render/public/jobs"):
            remove_tree(root / directory / cache)

    for directory in directories:
        remove_tree(root / directory / job_id)


@contextmanager
def workspace_lock(work: Path, *, cleaning: bool = False) -> Iterator[None]:
    work.mkdir(parents=True, exist_ok=True)
    with (work / "clean.lock").open("a") as stream:
        mode = fcntl.LOCK_EX | fcntl.LOCK_NB if cleaning else fcntl.LOCK_SH
        try:
            fcntl.flock(stream, mode)
        except BlockingIOError:
            raise RuntimeError("A job is using the workspace. Run clean again when it finishes.") from None
        yield


def remove_tree(path: Path) -> int:
    if path.is_symlink() or path.is_file():
        stat = path.lstat()
        path.unlink()
        return stat.st_blocks * 512 if stat.st_nlink == 1 else 0
    if path.is_dir():
        size = sum(remove_tree(child) for child in path.iterdir())
        path.rmdir()
        return size
    return 0


def clean(root: Path) -> None:
    work = root / "work"
    with workspace_lock(work, cleaning=True):
        jobs = root / "render/public/jobs"
        paths = list(jobs.iterdir()) if jobs.is_dir() else []
        output = root / "output"
        outputs = list(output.iterdir()) if output.is_dir() else []
        history = work / "jobs.json"
        if history.is_file():
            known = {job["id"] for job in json.loads(history.read_text())}
            paths.extend(p for p in outputs if p.name not in known and
                         (re.fullmatch("[0-9a-f]{32}", p.name) or (work / "web-jobs" / p.name).is_dir()))
        paths.extend(p for p in work.rglob("*.wav") if p.is_file() or p.is_symlink())
        for directory in (work, output, root / "input"):
            for base, dirs, _ in os.walk(directory):
                # URL downloads use direct children of input. User source folders may live alongside them.
                if directory == root / "input" and Path(base) != directory:
                    dirs.clear()
                    continue
                for name in dirs.copy():
                    path = Path(base) / name
                    if re.fullmatch(r"tmp[a-z0-9_]{8}", name):
                        paths.append(path)
                        dirs.remove(name)
        freed = sum(remove_tree(path) for path in paths)
        print(f"Freed {freed:,} bytes ({freed / 10**9:.2f} GB).")


def autostart(root: Path, install: bool) -> None:
    target = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    if install:
        target.parent.mkdir(parents=True, exist_ok=True)
        work = root / "work"
        work.mkdir(exist_ok=True)
        config = {"Label": LABEL, "ProgramArguments": [str(root / "clipforge"), "share"],
                  "WorkingDirectory": str(root), "RunAtLoad": True, "KeepAlive": True,
                  "ThrottleInterval": 30, "StandardOutPath": str(work / "server.log"),
                  "StandardErrorPath": str(work / "server.log"),
                  "EnvironmentVariables": {"PATH": os.environ["PATH"], "CLIPFORGE_LAUNCHD": "1"}}
        pending = target.with_suffix(".tmp")
        pending.write_bytes(plistlib.dumps(config))
        pending.replace(target)
        print(f"Installed {target}. Shared service starts at next login.")
    else:
        service = f"gui/{os.getuid()}/{LABEL}"
        if subprocess.run(["launchctl", "print", service], capture_output=True).returncode == 0:
            subprocess.run(["launchctl", "bootout", service], check=True)
        target.unlink(missing_ok=True)
        print("Autostart removed.")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["clean"]:
            clean(ROOT)
        elif sys.argv[1:] in (["install-autostart"], ["uninstall-autostart"]):
            autostart(ROOT, sys.argv[1] == "install-autostart")
        else:
            sys.exit("Expected clean, install-autostart or uninstall-autostart.")
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
