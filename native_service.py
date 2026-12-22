"""Standalone, loopback-only trusted-account native worker. Never launch from the bridge."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from owner_files import check

from bridge import endpoint, JSONClient

TOOLS = {"hermes": ("read_file", "search_files"), "pi": ("read", "grep", "find", "ls")}


def tools_for(kind, search):
    if type(search) is not bool:
        raise ValueError("Expected search boolean")
    return list(TOOLS[kind] if search else TOOLS[kind][:1])


def checked_arguments(work, name, args):
    # Native harnesses re-open paths. A dedicated account is still required.
    if not isinstance(args, dict):
        raise ValueError("Bad arguments")
    if name in {"write", "write_file"}:
        if (set(args) != {"path", "content"} or args["path"] != "draft.txt"
                or not isinstance(args["content"], str)
                or not 1 <= len(args["content"].encode()) <= 8192 or "\0" in args["content"]):
            raise ValueError("Temporary draft only")
        return dict(args, path=str(work/"draft.txt"))
    allowed = {"read": {"path", "offset", "limit"}, "read_file": {"path", "offset", "limit"},
               "find": {"pattern", "path", "limit"}, "ls": {"path", "limit"},
               "grep": {"pattern", "path", "literal", "ignoreCase", "limit"},
               "search_files": {"pattern", "path", "target", "limit"}}
    if name not in allowed or set(args)-allowed[name]:
        raise ValueError("Unsupported arguments")
    raw = args.get("path", ".")
    if not isinstance(raw, str) or not raw or len(raw) > 512 or raw.startswith(("\\", "//")):
        raise ValueError("Bad path")
    path = work / raw
    rel = path.relative_to(work)
    for part in rel.parts:
        check(part)
    if path.resolve(strict=True) != path or (path.is_file() and path.stat().st_nlink != 1):
        raise ValueError("Indirect path")
    if "pattern" in args:
        pattern = args["pattern"]
        if (not isinstance(pattern, str) or not 1 <= len(pattern) <= 160
                or any(x in pattern for x in ("..", "/", "\\", "\0", chr(96), "$"))
                or pattern.startswith("-")):
            raise ValueError("Bad pattern")
    return dict(args, path=str(path))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def receive(self, key):
        self.connection.settimeout(5)
        if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer "+key):
            raise ValueError("Authentication required")
        n = int(self.headers.get("Content-Length", "0"))
        if not 0 < n <= 1048576 or self.headers.get("Transfer-Encoding"):
            raise ValueError("Bad length")
        return json.loads(self.rfile.read(n))

    def respond(self, body, stream=False):
        data = body.encode() if stream else json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Relay(Handler):
    """Normalize non-streaming OpenAI responses. Reject unapproved native calls before dispatch."""
    def do_POST(self):
        try:
            s = self.server
            req = self.receive(s.key)
            if self.path == "/api/show":
                # Hermes optionally probes for Ollama metadata. No upstream pass-through.
                self.send_error(404)
                return
            if (self.path != "/v1/chat/completions" or req.get("model") != s.model or
                    s.calls >= 8 or req.get("functions")):
                raise ValueError()
            offered = {x["function"]["name"] for x in req.get("tools", [])}
            if not offered <= set(s.tools):
                raise ValueError("Additional tools")
            req.pop("stream_options", None)
            stream = req.get("stream", False)
            req["stream"] = False
            s.calls += 1
            reply = s.client.call("/chat/completions", req)
            msg = reply["choices"][0]["message"]
            if msg.get("function_call") or msg["role"] != "assistant":
                raise ValueError()
            clean = dict(role="assistant", content=msg.get("content"))
            if clean["content"] is not None and not isinstance(clean["content"], str):
                raise ValueError()
            calls = msg.get("tool_calls") or []
            if len(calls) > 4:
                raise ValueError()
            if calls:
                clean["tool_calls"] = []
                for call in calls:
                    fn = call["function"]
                    if (call["type"] != "function" or fn["name"] not in offered or
                            not isinstance(json.loads(fn["arguments"]), dict)):
                        raise ValueError()
                    args = checked_arguments(s.work, fn["name"], json.loads(fn["arguments"]))
                    if fn["name"] in ("write", "write_file"):
                        if s.draft is not None:
                            raise ValueError("Only one temporary draft permitted")
                        s.draft = args["content"]
                    clean["tool_calls"].append(dict(type="function", id=call["id"],
                        function=dict(name=fn["name"], arguments=json.dumps(args))))
            reason = "tool_calls" if calls else "stop"
            common = dict(id="chatcmpl-"+secrets.token_hex(8), model=s.model, created=int(time.time()))
            if stream:
                for i, item in enumerate(clean.get("tool_calls", [])):
                    item["index"] = i
                chunks = [dict(common, object="chat.completion.chunk",
                               choices=[dict(index=0, delta=d, finish_reason=r)])
                          for d, r in ((clean, None), ({}, reason))]
                self.respond("".join("data: "+json.dumps(x)+"\n\n" for x in chunks)+"data: [DONE]\n\n", True)
            else:
                self.respond(dict(common, object="chat.completion",
                                  choices=[dict(index=0, message=clean, finish_reason=reason)],
                                  usage=reply.get("usage")))
        except Exception:
            if self.server.debug:
                import traceback
                traceback.print_exc()
            self.server.failed = True
            self.send_error(400)


def run(cfg, key, text, debug=False):
    tools = tools_for(cfg["kind"], cfg["search"])
    draft = text and text.startswith(("\u8bf7\u8d77\u8349 ", "draft "))
    if draft:
        if cfg.get("allow_draft") is not True:
            raise ValueError("Drafts disabled")
        tools = ["write" if cfg["kind"] == "pi" else "write_file"]
        text = "Use the write tool exactly once to create draft.txt. "+text
    work = Path(cfg["workdir"])
    if not work.is_absolute() or work.resolve(strict=True) != work or not work.is_dir():
        raise ValueError("Expected dedicated work directory")
    with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Relay) as relay:
        if draft:
            work = Path(tmp)/"scratch"
            work.mkdir()
        relay.draft = None
        relay.work = work
        relay.debug = debug
        relay.key = secrets.token_hex(24)
        relay.model, relay.tools, relay.calls, relay.failed = cfg["model"], tools, 0, False
        relay.client = JSONClient(endpoint(cfg["url"], loopback=True), key, timeout=30)
        child = dict(kind=cfg["kind"], model=cfg["model"], tools=tools, install=cfg["install"],
                     node=cfg.get("node"), ask=text is not None, url=f"http://127.0.0.1:{relay.server_port}/v1")
        env = dict(TERMINAL_CWD=str(work), HOME=tmp, USERPROFILE=tmp, HERMES_HOME=str(Path(tmp)/"hermes"),
                   PI_CODING_AGENT_DIR=str(Path(tmp)/"pi"), MODEL_KEY=relay.key,
                   RUN_CONFIG=json.dumps(child), PATH="/usr/local/bin:/usr/bin:/bin",
                   TMP=tmp, TEMP=tmp, TMPDIR=tmp, PYTHONUTF8="1", CI="true",
                   HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                   NO_PROXY="localhost,127.0.0.1", HF_HUB_OFFLINE="1")
        if os.name == "nt":
            system = os.environ["SYSTEMROOT"]
            env.update(SYSTEMROOT=system, WINDIR=system, PATH=system+"\\System32",
                       APPDATA=tmp, LOCALAPPDATA=tmp, PROGRAMDATA=tmp)
        exe = cfg.get("python", sys.executable)
        if os.name == "nt" and cfg["kind"] == "hermes":
            git = Path(cfg["install"]).parent/"git"
            if not (git/"bin/bash.exe").is_file():
                raise ValueError("Dedicated Git Bash required")
            env["PATH"] = os.pathsep.join(map(str, (git/"bin", git/"usr/bin", Path(exe).parent, env["PATH"])))
        if cfg["search"] and cfg.get("rg"):
            rg = Path(cfg["rg"])
            if not rg.is_absolute() or rg.name not in ("rg.exe", "rg") or not rg.is_file():
                raise ValueError("Expected trusted ripgrep installation")
            env["PATH"] += os.pathsep + str(rg.parent)
        for path in [exe, cfg["install"]] + ([cfg["node"]] if cfg.get("node") else []):
            if not Path(path).is_absolute() or not Path(path).exists():
                raise ValueError("Absolute installed program required")
        thread = threading.Thread(target=relay.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryFile() as output:
                p = subprocess.Popen([exe, "-I", "-B", "-X", "utf8", str(Path(__file__).with_name("native_runner.py"))],
                                     cwd=work, env=env, stdin=subprocess.PIPE, stdout=output,
                                     stderr=None if debug else subprocess.DEVNULL, start_new_session=os.name != "nt",
                                     creationflags=4 if os.name == "nt" else 0)
                job = None
                try:
                    if os.name == "nt":
                        import winjob
                        job = winjob.start(p)
                    p.communicate(input=(text or "").encode(), timeout=80)
                finally:
                    if job:
                        winjob.K.CloseHandle(job)
                    if p.poll() is None:
                        if os.name == "nt":
                            p.kill()
                        else:
                            os.killpg(p.pid, signal.SIGKILL)
                    p.wait(timeout=5)
                    p.stdin.close()
                output.seek(0)
                result = output.read(65537)
                if (p.returncode or relay.failed or not 0 < len(result) <= 65536
                        or (text is not None and not relay.calls)):
                    raise ValueError("Native turn failed")
                if draft:
                    if relay.draft is None:
                        raise ValueError("Missing draft")
                    written = (work/"draft.txt").read_text(encoding="utf8")
                    if written != relay.draft.replace("\r\n", "\n"):
                        raise ValueError("Unverified draft")
                    return "Temporary draft (not saved):\n"+written
                return result.decode().strip()
        finally:
            relay.shutdown()
            thread.join()


class Worker(Handler):
    def do_POST(self):
        try:
            s = self.server
            body = self.receive(s.key)
            if self.path == "/check" and body == {}:
                self.respond(dict(kind=s.cfg["kind"], allow_draft=s.cfg.get("allow_draft", False), tools=tools_for(s.cfg["kind"], s.cfg["search"])))
                return
            if (self.path != "/ask" or set(body) != {"question", "kind", "tools", "allow_draft"} or
                    body["allow_draft"] is not s.cfg.get("allow_draft", False) or
                    body["kind"] != s.cfg["kind"] or body["tools"] != tools_for(s.cfg["kind"], s.cfg["search"]) or
                    not isinstance(body["question"], str) or not 1 <= len(body["question"]) <= 1400):
                raise ValueError()
            self.respond(dict(answer=run(s.cfg, s.model_key, body["question"])))
        except Exception:
            self.send_error(400)


def serve(cfg, key, model_key, lab_stop=None):
    if (cfg.get("trust_account") is not True or len(key) < 32 or not model_key or key == model_key
            or type(cfg.get("allow_draft", False)) is not bool
            or not isinstance(cfg["port"], int) or (lab_stop is None and not 1024 <= cfg["port"] <= 65535)):
        raise ValueError("Dedicated trusted account and distinct credentials required")
    if run(cfg, model_key, None) != "ready":
        raise ValueError("Native probe failed")
    with HTTPServer(("127.0.0.1", cfg["port"]), Worker) as service:
        service.cfg, service.key, service.model_key = cfg, key, model_key
        print("Ready", service.server_port, flush=True)
        if lab_stop is not None:
            def stop():
                lab_stop.readline()
                service.shutdown()
            threading.Thread(target=stop, daemon=True).start()
        service.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    if os.name == "nt":
        import ctypes
        elevated = ctypes.windll.shell32.IsUserAnAdmin()
    else:
        elevated = os.geteuid() == 0 or os.geteuid() != os.getuid()
    if elevated:
        raise SystemExit("Use a separate non-administrator account")
    serve(json.loads(args.config.read_text(encoding="utf-8")), os.environ.pop("OWNER_SERVICE_KEY"),
          os.environ.pop("NATIVE_MODEL_KEY"))
