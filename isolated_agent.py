"""Opt-in, offline Linux tool runner. Never run the agent outside the sandbox."""
import ctypes as c
import os
from pathlib import Path
import platform
import resource
import stat
import subprocess
import sys
import tempfile

COMMANDS = {
    "pi": ["-p", "--no-session"],
    "hermes": ["chat", "--query-file", "-", "--oneshot", "--quiet"],
}


def filter_file(output):
    # No network, including host vsock, abstract sockets or io_uring socket ops.
    # libseccomp rejects unexpected architectures. Unknown syscalls fail setup.
    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = c.c_void_p
    ctx = c.c_void_p(lib.seccomp_init(0x7fff0000))  # SCMP_ACT_ALLOW
    if not ctx:
        raise OSError("seccomp unavailable")
    try:
        for name in (b"socket", b"io_uring_setup", b"mount", b"setns", b"unshare",
                     b"ptrace", b"bpf", b"keyctl", b"add_key", b"request_key"):
            number = lib.seccomp_syscall_resolve_name(name)
            if number < 0 or lib.seccomp_rule_add(ctx, 0x00050001, number, 0):
                raise OSError("Cannot install syscall restriction")
        if lib.seccomp_export_bpf(ctx, output.fileno()):
            raise OSError("Cannot export syscall filter")
        output.seek(0)
    finally:
        lib.seccomp_release(ctx)


def limits():
    for key, limit in ((resource.RLIMIT_CPU, 60), (resource.RLIMIT_FSIZE, 8 << 20),
                       (resource.RLIMIT_NOFILE, 128), (resource.RLIMIT_NPROC, 256),
                       (resource.RLIMIT_CORE, 0)):
        soft, hard = resource.getrlimit(key)
        cap = min([limit] + [n for n in (soft, hard) if n != resource.RLIM_INFINITY])
        resource.setrlimit(key, (cap, cap))


def sandbox(root, command, payload, timeout=90):
    with tempfile.TemporaryFile() as policy, tempfile.TemporaryFile() as out:
        filter_file(policy)
        args = ["/usr/bin/bwrap", "--unshare-user", "--unshare-pid", "--unshare-net",
                "--unshare-ipc", "--unshare-uts", "--disable-userns", "--new-session",
                "--die-with-parent", "--cap-drop", "ALL", "--clearenv",
                "--ro-bind", str(root), "/", "--dev", "/dev",
                "--size", "67108864", "--tmpfs", "/tmp", "--dir", "/tmp/work",
                "--chdir", "/tmp/work", "--setenv", "PATH", "/bin:/usr/bin",
                "--setenv", "HOME", "/tmp", "--setenv", "HERMES_HOME", "/tmp/hermes",
                "--setenv", "PI_CODING_AGENT_DIR", "/tmp/pi",
                "--seccomp", str(policy.fileno()), "--", *command]
        # Single-threaded CLI only. Write output to an unlinked bounded file.
        subprocess.run(args, input=payload, stdout=out, stderr=subprocess.DEVNULL,
                       env={}, close_fds=True, pass_fds=(policy.fileno(),), check=True,
                       timeout=timeout, preexec_fn=limits)
        out.seek(0)
        data = out.read(65537)
        if not data.strip() or len(data) > 65536:
            raise ValueError("Invalid agent output")
        return data.decode("utf-8")


class OfflineAgent:
    def __init__(self, cfg):
        if (sys.platform != "linux" or os.getuid() == 0 or os.geteuid() != os.getuid()
                or platform.machine() != "x86_64" or "microsoft" in platform.release().lower()
                or Path("/proc/sys/fs/binfmt_misc/WSLInterop").exists()):
            raise ValueError("Requires non-root native Linux x86-64")
        if set(cfg) != {"kind", "rootfs", "offline_tools"} or cfg["offline_tools"] is not True:
            raise ValueError("Explicit offline tool opt-in required")
        root = Path(cfg["rootfs"])
        if (not root.is_absolute() or ".." in root.parts or root.resolve(strict=True) != root
                or root == Path("/") or root.stat().st_uid != os.getuid()
                or stat.S_IMODE(root.stat().st_mode) != 0o700):
            raise ValueError("Dedicated trusted private runtime required")
        for sub in ("tmp", "dev", "bin"):
            if (root/sub).is_symlink() or not (root/sub).is_dir():
                raise ValueError("Invalid runtime layout")
        kind = cfg["kind"]
        self.args = ["/bin/" + kind, *COMMANDS[kind]]
        self.root = root
        help_args = ["chat"] if kind == "hermes" else []
        help_text = sandbox(root, [self.args[0], *help_args, "--help"], b"", 12)
        if not all(flag in help_text for flag in self.args[1:] if flag.startswith("-") and flag != "-"):
            raise ValueError("Unsupported agent CLI")

    def ask(self, question):
        return sandbox(self.root, self.args, question.encode("utf-8"))

if __name__ == "__main__":
    # Standalone helper keeps preexec_fn outside the threaded router.
    import json
    settings, question = json.load(sys.stdin)
    agent = OfflineAgent(settings)
    if question is not None:
        sys.stdout.buffer.write(agent.ask(question).encode("utf-8"))
