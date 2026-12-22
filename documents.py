"""Bounded, explicit manifests shared by otherwise separate processes."""
import os
from pathlib import Path, PurePosixPath
import re
import stat

from approval import ALIAS
import portable

LIMIT_BYTES = 24_000
LIMIT_FILES = 8


def relative_parts(value):
    if not isinstance(value, str) or "\x00" in value or "\\" in value:
        raise ValueError("Invalid manifest path")
    path = PurePosixPath(value)
    parts = value.split("/")
    if path.is_absolute() or not parts or any(p in {"", ".", ".."} for p in parts):
        raise ValueError("Manifest entries must be simple relative paths")
    if portable.WINDOWS:
        for part in parts:
            portable.winfiles.component(part)
    return parts


def read_regular(path, remaining):
    if path.suffix.lower() not in {".txt", ".md", ".json", ".yaml", ".yml", ".csv", ".toml"}:
        raise ValueError("Unapproved text extension")
    raw = bounded_file(path, remaining)
    if b"\0" in raw:
        raise ValueError("Expected text")
    return raw.decode("utf-8"), len(raw)


def bounded_file(path, remaining):
    # Walk every component by descriptor. Symlinks and TOCTOU pathname swaps cannot
    # redirect an already opened directory descriptor to a different pathname.
    pieces = path.parts
    if not path.is_absolute() or len(pieces) < 2 or ".." in pieces:
        raise ValueError("Source must be a fixed absolute path")
    if portable.WINDOWS:
        return portable.winfiles.read_bytes(path, remaining, binary=True)
    dfd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in pieces[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd)
            os.close(dfd)
            dfd = child
        fd = os.open(pieces[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > remaining:
                raise ValueError("Source must be a bounded, non-hardlinked regular file")
            raw = stream.read(remaining + 1)
            if len(raw) > remaining:
                raise ValueError("Source must be bounded UTF-8 text")
            return raw
    finally:
        os.close(dfd)


class Sources:
    def __init__(self, cfg):
        self.entries = {}
        for alias, spec in cfg.items():
            if not isinstance(alias, str) or not ALIAS.fullmatch(alias):
                raise ValueError("Invalid source alias")
            if not isinstance(spec, dict) or set(spec) not in ({"file"}, {"directory", "files"}):
                raise ValueError("Specify one file or one directory with an explicit manifest")
            if "file" in spec:
                p = Path(spec["file"]).expanduser()
                if not p.is_absolute() or ".." in p.parts:
                    raise ValueError("Source path must be absolute")
                self.entries[alias] = [(p.name, p)]
            else:
                p = Path(spec["directory"]).expanduser()
                manifest = spec["files"]
                if (not p.is_absolute() or ".." in p.parts or not isinstance(manifest, list)
                        or not 1 <= len(manifest) <= LIMIT_FILES):
                    raise ValueError("Invalid source directory manifest")
                self.entries[alias] = [(name, p.joinpath(*relative_parts(name))) for name in manifest]

    def read(self, alias):
        remain = LIMIT_BYTES
        documents = {}
        for label, path in self.entries[alias]:
            contents, read = read_regular(path, remain)
            documents[label] = contents
            remain -= read
        return documents


class ProjectSearch:
    """One operator-defined public manifest. Queries never select paths."""
    def __init__(self, manifest):
        self.sources = Sources({"shared": manifest})
        self.sources.read("shared")  # fail on invalid entries during --check

    def search(self, question):
        terms = set(re.findall(r"\w{2,32}", question.casefold())[:32])
        terms.update(re.findall(r"(?=([\u3400-\u9fff]{2}))", question)[:32])
        candidates = []
        for name, content in self.sources.read("shared").items():
            for number, line in enumerate(content.splitlines(), 1):
                folded = line.casefold()
                hits = sum(term in folded for term in terms)
                if hits:
                    candidates.append((hits, name, number, line[:320]))
        candidates.sort(key=lambda item: -item[0])
        return [{"file": n, "line": i, "text": text}
                for _, n, i, text in candidates[:8]]
