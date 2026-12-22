"""Private Mattermost files. In-memory downloads, exact-byte output grants."""
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
import re
import secrets
import struct
import zlib

from approval import ALIAS
from documents import bounded_file
from thread_context import IDENT

LIMIT = 256 * 1024
TEXT_LIMIT = 24000
TYPES = {"txt": {"text/plain"}, "md": {"text/markdown", "text/plain", "text/x-markdown"},
         "png": {"image/png"}}


def extension(name):
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.(txt|md|png)", name)
            or PureWindowsPath(name).is_reserved()):
        raise ValueError("Unsupported filename")
    return name.split(".")[1]


def png_summary(data):
    # Accept only a minimal non-interlaced RGB/RGBA PNG. No ancillary payloads.
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Not PNG")
    pos, stream, header = 8, bytearray(), None
    while pos+12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos+8+length
        if end+4 > len(data) or zlib.crc32(data[pos+4:end]) != int.from_bytes(data[end:end+4], "big"):
            raise ValueError("Invalid PNG chunk")
        chunk = data[pos+8:end]
        pos = end+4
        if not header and kind == b"IHDR" and length == 13:
            w, h, depth, mode, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if not (1 <= w <= 512 and 1 <= h <= 512 and depth == 8 and mode in (2, 6)
                    and not (comp or filt or interlace)):
                raise ValueError("PNG dimensions or encoding")
            header = w, h
        elif header and kind == b"IDAT":
            stream.extend(chunk)
        elif header and stream and kind == b"IEND" and not length and pos == len(data):
            stride = 1+w*(3 if mode == 2 else 4)
            decoder = zlib.decompressobj()
            try:
                pixels = decoder.decompress(stream, stride*h+1)
            except zlib.error as exc:
                raise ValueError("PNG stream") from exc
            if (len(pixels) != stride*h or not decoder.eof or decoder.unused_data
                    or any(x > 4 for x in pixels[::stride])):
                raise ValueError("Invalid PNG pixels")
            return {"width": w, "height": h}
        else:
            raise ValueError("Unsupported PNG chunk")
    raise ValueError("Incomplete PNG")


def inspect_file(name, data):
    ext = extension(name)
    if not 0 < len(data) <= LIMIT:
        raise ValueError("File size")
    if ext == "png":
        return png_summary(data)
    if len(data) > TEXT_LIMIT:
        raise ValueError("Text size")
    text = data.decode("utf-8-sig")
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in text):
        raise ValueError("Binary text")
    return {"untrusted_text": text[:6000], "truncated": len(text) > 6000}


def upload(mm, channel, name, data):
    if not IDENT.fullmatch(channel):
        raise ValueError("Invalid channel")
    ext = extension(name)
    boundary = secrets.token_hex(24)
    mime = {"txt": "text/plain", "md": "text/markdown", "png": "image/png"}[ext]
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="channel_id"\r\n\r\n{channel}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
            f'Content-Type: {mime}\r\n\r\n').encode() + data + f"\r\n--{boundary}--\r\n".encode()
    response = json.loads(mm.exchange("/files", body, "multipart/form-data; boundary="+boundary))
    infos = response["file_infos"]
    if len(infos) != 1:
        raise ValueError("Unexpected upload result")
    return infos[0]


def verify_info(info, author, channel, post, ident):
    ext = extension(info["name"])
    if (info.get("id") != ident or info.get("user_id") != author or info.get("delete_at")
            or (info.get("post_id") or "") != post or info.get("channel_id") not in (None, "", channel)
            or info.get("extension", "").lower() != ext
            or info.get("mime_type", "").split(";")[0].lower() not in TYPES[ext]
            or type(info.get("size")) is not int or not 0 < info["size"] <= (LIMIT if ext == "png" else TEXT_LIMIT)):
        raise ValueError("Unverified file metadata")


class ProjectFiles:
    def __init__(self, cfg, policy):
        if set(cfg) - {"audience_ids", "download", "output_dir", "artifacts"}:
            raise ValueError("Unknown file capability")
        self.audience = set(cfg["audience_ids"])
        if policy.own_id not in self.audience or not all(IDENT.fullmatch(i) for i in self.audience):
            raise ValueError("Invalid file audience")
        self.download = cfg.get("download") is True
        self.artifacts = cfg.get("artifacts", {})
        if self.artifacts:
            self.folder = Path(cfg["output_dir"])
            if not self.folder.is_absolute() or ".." in self.folder.parts or self.folder == Path(self.folder.anchor):
                raise ValueError("Dedicated absolute output directory required")
            for alias, spec in self.artifacts.items():
                if (not ALIAS.fullmatch(alias) or set(spec) != {"name", "sha256", "requester_ids"}
                        or not re.fullmatch("[0-9a-f]{64}", spec["sha256"])
                        or not spec["requester_ids"] or not set(spec["requester_ids"]) <= policy.humans & self.audience):
                    raise ValueError("Invalid file grant")
                self.output(spec)

    def output(self, spec):
        extension(spec["name"])
        data = bounded_file(self.folder/spec["name"], LIMIT)
        if sha256(data).hexdigest() != spec["sha256"]:
            raise ValueError("Unapproved output contents")
        inspect_file(spec["name"], data)
        return data

    def verify(self, thread):
        if self.audience != thread.audience:
            raise ValueError("Audience differs from approved membership")
        thread.verify()
        channel = thread.mm.call("/channels/"+thread.policy.channel)
        if channel.get("type") != "P" or channel.get("id") != thread.policy.channel or channel.get("delete_at"):
            raise ValueError("Channel is no longer private")
        for uid in {thread.original["user_id"], thread.post["user_id"], thread.policy.own_id}:
            user = thread.mm.call("/users/"+uid)
            if user.get("id") != uid or user.get("delete_at"):
                raise ValueError("Inactive participant")
            if uid in thread.policy.humans:
                if user.get("is_bot"):
                    raise ValueError("Expected human")
            elif (user.get("is_bot") is not True
                  or user.get("username") != thread.policy.peers.get(uid, thread.policy.name)):
                raise ValueError("Unexpected bot")

    def receive(self, thread):
        post = thread.post
        ids = post["file_ids"]
        if (not self.download or not isinstance(ids, list) or not 1 <= len(ids) <= 3
                or not all(isinstance(i, str) and IDENT.fullmatch(i) for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("Invalid files")
        self.verify(thread)
        mm = thread.mm
        rows = mm.call("/posts/"+post["id"]+"/files/info")
        if len(rows) != len(ids) or {i["id"] for i in rows} != set(ids):
            raise ValueError("Post attachment mismatch")
        items = []
        left = LIMIT
        for row in rows:
            ident = row["id"]
            info = mm.call("/files/"+ident+"/info")
            for record in (row, info):
                verify_info(record, post["user_id"], thread.policy.channel, post["id"], ident)
            if row["size"] != info["size"] or row["name"] != info["name"] or info["size"] > left:
                raise ValueError("Inconsistent file or aggregate size")
            data = mm.exchange("/files/"+ident, limit=info["size"])
            if len(data) != info["size"]:
                raise ValueError("Truncated attachment")
            items.append(dict(name=info["name"], **inspect_file(info["name"], data)))
            left -= len(data)
        self.verify(thread)
        return items

    def send(self, thread, alias):
        spec = self.artifacts.get(alias)
        if not spec or thread.post["user_id"] not in spec["requester_ids"]:
            raise ValueError("No explicit human release grant")
        data = self.output(spec)
        self.verify(thread)
        info = upload(thread.mm, thread.policy.channel, spec["name"], data)
        if not IDENT.fullmatch(info["id"]) or info["name"] != spec["name"] or info["size"] != len(data):
            raise ValueError("Upload response mismatch")
        verify_info(info, thread.policy.own_id, thread.policy.channel, "", info["id"])
        self.verify(thread)
        return info["id"]
