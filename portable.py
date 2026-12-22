"""Platform-specific state, config and process I/O."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import queue
import sqlite3
import subprocess
import threading
import time

WINDOWS = os.name == "nt"
if WINDOWS:
    import winfiles
else:
    import fcntl


def config_text(path):
    if WINDOWS:
        return winfiles.read_bytes(path, 128 * 1024, True).decode("utf-8-sig")
    return path.read_text(encoding="utf-8-sig")


def state(path):
    if WINDOWS:
        db = winfiles.database(path, lock=True)
        return db.pins, db
    if path.is_symlink() or path.exists() and (not path.is_file() or path.stat().st_mode & 0o077):
        raise ValueError("State file must be private")
    fd = os.open(path.with_name(path.name + ".lock"), os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    lock = os.fdopen(fd, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Also create private files when embedded without the CLI umask.
        state_fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(state_fd)
            if info.st_nlink != 1 or info.st_mode & 0o077:
                raise ValueError("State must have one private name")
            return lock, sqlite3.connect(path)
        finally:
            os.close(state_fd)
    except BaseException:
        lock.close()
        raise


def pin_pi(stack, argv, cwd, env):
    if WINDOWS:
        for arg in argv[:argv.index("--mode")]:
            path = Path(arg)
            for parent in reversed(path.parents):
                if parent != Path(path.anchor):
                    stack.enter_context(winfiles.opened(parent, directory=True))
            stack.enter_context(winfiles.opened(path, read=True))
        for folder in (cwd, Path(env["PI_CODING_AGENT_DIR"])):
            for parent in reversed(folder.parents):
                if parent != Path(folder.anchor):
                    stack.enter_context(winfiles.opened(parent, directory=True))
            winfiles.private(stack.enter_context(winfiles.opened(folder, directory=True)), True)


@contextmanager
def pi_stream(argv, cwd, env, payload, limit, legacy, timeout=90):
    """Bound both directions, including a child that never reads stdin."""
    events = queue.SimpleQueue()
    deadline = time.monotonic() + timeout
    with ExitStack() as stack:
        pin_pi(stack, argv, cwd, env)
        child = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                                 creationflags=4 if WINDOWS else 0)  # CREATE_SUSPENDED

        def write():
            try:
                data = memoryview(payload)
                while data:
                    sent = child.stdin.write(data)
                    if not sent:
                        raise BrokenPipeError()
                    data = data[sent:]
                if legacy:
                    child.stdin.close()
            except OSError as exc:
                events.put(exc)

        def read():
            try:
                total = 0
                while True:
                    chunk = child.stdout.read(8192)
                    total += len(chunk)
                    if total > limit:
                        raise ValueError("Oversize Pi output")
                    events.put(chunk)
                    if not chunk:
                        return
            except (ValueError, OSError) as exc:
                events.put(exc)

        def chunks():
            while True:
                try:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Pi did not settle")
                    item = events.get(timeout=remaining)
                except queue.Empty:
                    raise TimeoutError("Pi did not settle") from None
                if isinstance(item, Exception):
                    raise item
                if not item:
                    if not legacy or child.wait(timeout=max(0, deadline - time.monotonic())):
                        raise ValueError("Incomplete Pi output")
                    return
                yield item

        workers = [threading.Thread(target=f, daemon=True) for f in (write, read)]
        job = None
        try:
            if WINDOWS:
                from winjob import start
                job = start(child)
            for worker in workers:
                worker.start()
            yield chunks()
        finally:
            if job:
                winfiles.K.CloseHandle(job)
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
            for worker in workers:
                if worker.ident is not None:
                    worker.join(timeout=1)
            child.stdin.close()
            child.stdout.close()
