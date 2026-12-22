"""One current owner post authorizes one bounded, read-only operation."""
from contextlib import contextmanager, ExitStack
import ctypes as c
from itertools import islice
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata

WINDOWS = os.name == "nt"
LIMIT = 16384
BLOCK = re.compile(r"password|passwd|secret|credential|token|cookie|history|session|"
                   r"api[_ -]?key|access[_ -]?key|private[_ -]?key|bearer\s|keychain|keyring|keystore|id_rsa|id_ed25519|"
                   r"auth|wallet|login|密钥|密码|凭证|令牌|聊天记录", re.I)
SYSTEM = {"appdata", "programdata", "windows", "system32", "program files",
          "program files (x86)", "etc", "proc", "dev", "sys", "var", "boot",
          "root", "library", "config", "profiles", "chats", "conversations",
          "hermes", "codex", "chrome", "firefox", "edge", "mattermost", "ssh",
          "aws", "gcloud", "azure", "gnupg", "secrets", "backups", "keys"}
ACTION = re.compile(r"^(?:请)?(?:帮我)?(读取|读一下|打开|查看|列出|浏览|搜索|查找|read\b|list\b|search\b)"
                    r"\s*(?:目录|文件夹|文件)?\s*(.*)$", re.I)
HELP = '请明确指定已授权的本机绝对路径，例如 读取 "完整路径" 总结内容、列出 "目录路径" 或 搜索 "目录路径" 关键词。'
DENIED = "无法安全访问。请检查授权范围、链接、敏感名称、文件类型和大小。"


def check(part):
    value = unicodedata.normalize("NFKC", part).casefold()
    if (not value or value.startswith((".", "$", " ")) or value.endswith((" ", "."))
            or not value.isprintable() or re.search(r'[:/\\~*?"<>|]', value)
            or value in SYSTEM or BLOCK.search(value)):
        raise ValueError("Restricted name")


def path_of(raw):
    if not isinstance(raw, str) or len(raw) > 512 or raw.startswith(("//", "\\")):
        raise ValueError("Local path required")
    path = Path(raw)
    if not path.is_absolute() or len(path.parts) > 32:
        raise ValueError("Absolute path required")
    for part in path.parts[1:]:
        check(part)
    if WINDOWS:
        import winfiles
        winfiles.native(path)
    return path


def permitted_file(path):
    if path.suffix.lower() not in {".txt", ".md", ".csv", ".tsv", ".rst"}:
        raise ValueError("Unsupported file")


if WINDOWS:
    import winfiles as win
    from ctypes import wintypes as w

    def identity(h, path):
        info = (w.DWORD * 13)()
        win.require(win.K.GetFileInformationByHandle(h, win.ref(info)))
        name = c.create_unicode_buffer(32768)
        n = win.K.GetFinalPathNameByHandleW(h, name, len(name), 2)
        if (not 0 < n < len(name) or name.value != win.native(path)
                or info[0] & (0x400 | 0x1000 | 0x4 | 0x2) and path != Path(path.anchor)):
            raise ValueError("Noncanonical or hidden object")
        return info[7], info[11], info[12]

    @contextmanager
    def directory(path, stack):
        h = stack.enter_context(win.opened(path, directory=True, read=True))
        yield h, identity(h, path)

    def names(h):
        # FILE_FULL_DIR_INFO, FileFullDirectoryInfo. No pathname re-open.
        buf = c.create_string_buffer(32768)
        while win.K.GetFileInformationByHandleEx(h, 14, buf, len(buf)):
            offset = 0
            while True:
                size = w.DWORD.from_buffer(buf, offset+60).value
                if size % 2 or offset+68+size > len(buf):
                    raise ValueError("Invalid directory record")
                yield buf.raw[offset+68:offset+68+size].decode("utf-16-le")
                delta = w.DWORD.from_buffer(buf, offset).value
                if not delta:
                    break
                offset += delta
        if c.get_last_error() != 18:
            raise c.WinError(c.get_last_error())

    def inspect(parent, path, read):
        with win.opened(path, read=read) as h:
            key = identity(h, path)
            if read:
                buf, count = c.create_string_buffer(LIMIT+1), w.DWORD()
                win.require(win.K.ReadFile(h, buf, len(buf), win.ref(count), None))
                if identity(h, path) != key:
                    raise ValueError("File changed")
                return buf.raw[:count.value]
else:
    def mount_id(fd):
        with open(f"/proc/self/fdinfo/{fd}", "rb") as meta:
            for line in meta:
                if line.startswith(b"mnt_id:"):
                    return int(line.split()[1])
        raise ValueError("Missing mount identity")

    def canonical(fd, path):
        if os.readlink(f"/proc/self/fd/{fd}") != str(path):
            raise ValueError("Object moved")

    @contextmanager
    def directory(path, stack):
        if sys.platform != "linux":
            raise ValueError("Linux required")
        fd = os.open(path.name or "/", os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY,
                     dir_fd=getattr(stack, "parent_fd", None))
        stack.callback(os.close, fd)
        stack.parent_fd = fd
        info = os.fstat(fd)
        buf = (c.c_long * 64)()
        if c.CDLL(None).fstatfs(fd, buf) or buf[0] not in (0xEF53, 0x58465342, 0x9123683E, 0x794C7630, 0x01021994):
            raise ValueError("Unsupported filesystem")
        canonical(fd, path)
        yield fd, (mount_id(fd), info.st_dev, info.st_ino)

    def names(h):
        with os.scandir(h) as entries:
            for entry in entries:
                yield entry.name

    def inspect(parent, path, read):
        fd = os.open(path.name, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
        try:
            canonical(fd, path)
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                    or mount_id(fd) != mount_id(parent)):
                raise ValueError("Unsupported file")
            if read:
                with open(f"/proc/self/fd/{fd}", "rb", buffering=0) as f:
                    data = f.read(LIMIT+1)
                    canonical(fd, path)
                    after = os.fstat(f.fileno())
                    if (not os.path.samestat(before, after) or after.st_nlink != 1
                            or before.st_ctime_ns != after.st_ctime_ns or len(data) != after.st_size):
                        raise ValueError("File changed")
                    return data
        finally:
            os.close(fd)


@contextmanager
def walk(path, root, expected=None):
    with ExitStack() as stack:
        key = None
        for part in [*reversed(path.parents), path]:
            handle, ident = stack.enter_context(directory(part, stack))
            if part == root:
                key = ident
                if expected and key != expected:
                    raise ValueError("Root replaced")
            elif key and ident[0] != key[0]:
                raise ValueError("Volume changed")
        if not key:
            raise ValueError("Root missing")
        yield handle, key


def decode(data):
    if len(data) > LIMIT:
        raise ValueError("Too large")
    text = data.decode("utf-8-sig")
    if (any(ord(ch) < 32 and ch not in "\t\n\r" for ch in text)
            or BLOCK.search(text) or re.search(r"BEGIN .*KEY|Bearer\s|gh[pousr]_|github_pat_|sk-|AKIA", text)):
        raise ValueError("Binary or sensitive")
    return text


class Browser:
    def __init__(self, roots):
        if not isinstance(roots, list) or not 1 <= len(roots) <= 8:
            raise ValueError("Explicit owner roots required")
        self.roots = {}
        for raw in roots:
            path = path_of(raw)
            with walk(path, path) as (_, key):
                self.roots[path] = key

    def query(self, match):
        verb, rest = match.groups()
        parts = re.fullmatch(r'(?:"([^"]+)"|“([^”]+)”|(\S+))(?:\s+(.+))?', rest)
        if not parts:
            return HELP, None
        raw = next(v for v in parts.groups()[:3] if v)
        if not Path(raw).is_absolute():
            return HELP, None
        path = path_of(raw)
        root = next((r for r in self.roots if path.is_relative_to(r)), None)
        if root is None:
            raise ValueError("Outside roots")
        task = parts[4] or ""
        verb = verb.lower()
        if verb in ("搜索", "查找", "search", "列出", "浏览", "list"):
            search = verb in ("搜索", "查找", "search")
            if search and not 1 <= len(task) <= 64:
                return HELP, None
            with walk(path, root, self.roots[root]) as (parent, _):
                result = []
                attempts = 0
                for name in islice(names(parent), 64):
                    if len(result) >= 24:
                        break
                    try:
                        check(name)
                        child = path/name
                        if not search:
                            try:
                                with walk(child, root, self.roots[root]):
                                    result.append(name+"/")
                                    continue
                            except OSError:
                                pass
                        permitted_file(child)
                        if search:
                            if attempts >= 4:
                                break
                            attempts += 1
                            text = decode(inspect(parent, child, True))
                            if task.casefold() not in text.casefold():
                                continue
                        else:
                            inspect(parent, child, False)
                        result.append(name)
                    except (ValueError, OSError):
                        continue
                return "有限结果（非递归）\n" + "\n".join(result[:24]), None
        permitted_file(path)
        with walk(path.parent, root, self.roots[root]) as (parent, _):
            return task or "概括这份文本的主要内容", decode(inspect(parent, path, True))
