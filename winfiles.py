"""Local fixed-volume files only. No shell, no reparse traversal."""
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import re
import sqlite3
import sys

K = c.WinDLL("kernel32", use_last_error=True)
A = c.WinDLL("advapi32", use_last_error=True)
N = c.WinDLL("ntdll")
P = c.c_void_p
ref = c.byref


def require(result):
    if not result:
        raise c.WinError(c.get_last_error())


class Unicode(c.Structure):
    _fields_ = [("length", w.WORD), ("capacity", w.WORD), ("text", w.LPWSTR)]


class Object(c.Structure):
    _fields_ = [("size", w.ULONG), ("root", P), ("name", P),
                ("flags", w.ULONG), ("sd", P), ("qos", P)]


def current_sid():
    token = P()
    require(A.OpenProcessToken(P(-1), 8, ref(token)))
    try:
        buf = c.create_string_buffer(512)
        require(A.GetTokenInformation(token, 1, buf, len(buf), ref(w.DWORD())))
        out = w.LPWSTR()
        require(A.ConvertSidToStringSidW(P.from_buffer(buf), ref(out)))
        try:
            return out.value
        finally:
            K.LocalFree(out)
    finally:
        K.CloseHandle(token)


SID = current_sid()


def private(handle, directory=False):
    sd = P()
    code = A.GetSecurityInfo(handle, 1, 5, None, None, None, None, ref(sd))
    if code:
        raise c.WinError(code)
    try:
        out = w.LPWSTR()
        require(A.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, 5, ref(out), None))
        try:
            prefix = "O:" + SID + "D:"
            valid = ["P(A;OICI;FA;;;" + SID + ")"] if directory else [
                "AI(A;ID;FA;;;" + SID + ")", "(A;ID;FA;;;" + SID + ")",
                "P(A;;FA;;;" + SID + ")"]
            if out.value not in [prefix + acl for acl in valid]:
                raise ValueError("Expected a private profile created by winfiles.py")
        finally:
            K.LocalFree(out)
    finally:
        K.LocalFree(sd)


def component(name):
    if (not name or name.endswith((" ", ".")) or Path(name).is_reserved()
            or re.search(r'[<>:"/\\|?*\x00-\x1f~]', name)):
        raise ValueError("Unsafe Windows path component")


def native(path):
    if (not path.is_absolute() or not re.fullmatch("[A-Za-z]:", path.drive)
            or len(str(path).encode("utf-16-le")) > 64000):
        raise ValueError("Absolute local path required")
    for part in path.parts[1:]:
        component(part)
    target = c.create_unicode_buffer(1024)
    require(K.QueryDosDeviceW(path.drive, target, len(target)))
    if (not re.fullmatch(r"\\Device\\HarddiskVolume\d+", target.value)
            or K.GetDriveTypeW(path.anchor) != 3):
        raise ValueError("Fixed local drive required")
    return target.value + "\\" + "\\".join(path.parts[1:])


@contextmanager
def opened(path, *, directory=False, create=False, exclusive=False, read=False, new_sd=None):
    # OBJ_DONT_REPARSE fails the entire NT lookup, including intermediate links.
    name = Unicode()
    text = c.create_unicode_buffer(native(path))
    N.RtlInitUnicodeString(ref(name), text)
    obj = Object(c.sizeof(Object), None, c.addressof(name), 0x1040, new_sd, None)
    io = (P * 2)()
    h = P()
    access = 0x120080 | int(read or exclusive)  # synchronize, read control, attributes
    share = 0 if exclusive else (1 if read else 3)  # never share delete
    options = 0x20 | (1 if directory else 0x40)
    status = N.NtCreateFile(ref(h), access, ref(obj), io, None, 0, share,
                            2 if new_sd else (3 if create else 1), options, None, 0)
    if status < 0:
        raise c.WinError(N.RtlNtStatusToDosError(status))
    try:
        info = (w.DWORD * 13)()  # BY_HANDLE_FILE_INFORMATION
        require(K.GetFileInformationByHandle(h, ref(info)))
        if (K.GetFileType(h) != 1 or info[0] & 0x400 or
                (not directory and info[10] != 1)):
            raise ValueError("Unsupported file or link")
        yield h
    finally:
        K.CloseHandle(h)


def read_bytes(path, limit, protected=False, *, binary=False):
    with opened(path, read=True) as h:
        if protected:
            private(h)
        buf = c.create_string_buffer(limit + 1)
        count = w.DWORD()
        require(K.ReadFile(h, buf, len(buf), ref(count), None))
        if count.value > limit or (not binary and b"\0" in buf.raw[:count.value]):
            raise ValueError("Expected bounded text")
        return buf.raw[:count.value]


def init(path):
    # Create a fresh profile with a protected inheritable user-only DACL.
    sd = P()
    require(A.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        "O:" + SID + "D:P(A;OICI;FA;;;" + SID + ")", 1, ref(sd), None))
    try:
        with opened(path, directory=True, new_sd=sd.value) as h:
            private(h, True)
    finally:
        K.LocalFree(sd)


class Connection(sqlite3.Connection):
    def close(self):
        try:
            super().close()
        finally:
            self.pins.close()


def database(path, readonly=False, lock=False):
    # SQLite reopens names. Pin ancestors and database for connection lifetime.
    # Only this account may create SQLite sidecars inside the protected profile.
    if path.suffix.lower() not in (".sqlite", ".db") or len(str(path)) > 230:
        raise ValueError("Use a short .sqlite or .db path")
    native(path)
    with ExitStack() as pins:
        for parent in reversed(path.parents):
            if parent != Path(path.anchor):
                folder = pins.enter_context(opened(parent, directory=True))
        if path.parent == Path(path.anchor):
            raise ValueError("Missing profile")
        private(folder, True)
        if lock:
            guard = pins.enter_context(opened(Path(str(path) + ".lock"), create=True, exclusive=True))
            private(guard)
        private(pins.enter_context(opened(path, create=not readonly)))
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                with opened(Path(str(path) + suffix)) as h:
                    private(h)
            except FileNotFoundError:
                pass
        db = sqlite3.connect(path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"),
                             uri=True, factory=Connection)
        db.pins = pins.pop_all()
        return db


if __name__ == "__main__":
    init(Path(sys.argv[1]))
