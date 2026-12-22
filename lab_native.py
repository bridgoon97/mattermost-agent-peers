"""Synthetic OpenAI endpoint. The proof value must come back via a real tool result."""
import argparse
import json
from pathlib import Path
import secrets
import tempfile
import threading
from http.server import HTTPServer

from native_service import Handler, run, serve


class Model(Handler):
    def do_POST(self):
        s = self.server
        req = self.receive(s.key)
        name = "read" if s.kind == "pi" else "read_file"
        offered = {t["function"]["name"] for t in req["tools"]}
        draft = "write_file" if s.kind == "hermes" else "write"
        if offered == {draft}:
            if any(m["role"] == "tool" for m in req["messages"]):
                msg = dict(role="assistant", content="done")
            else:
                msg = dict(role="assistant", content=None, tool_calls=[dict(id="call_draft",
                    type="function", function=dict(name=draft,
                    arguments=json.dumps(dict(path="draft.txt", content="DRAFT438"))))])
            self.respond(dict(choices=[dict(message=msg)]))
            return
        assert name in offered
        tools = [m for m in req["messages"] if m["role"] == "tool"]
        if s.search and not tools:
            search = "ls" if s.kind == "pi" else "search_files"
            assert search in offered
            args = dict(path=".") if s.kind == "pi" else dict(pattern="*.txt", target="files", path=".")
            msg = dict(role="assistant", content=None, tool_calls=[dict(id="call_listing",
                type="function", function=dict(name=search, arguments=json.dumps(args)))])
            self.respond(dict(choices=[dict(message=msg)]))
            return
        if s.search:
            if "fixture.txt" not in json.dumps(tools[0]):
                print("Native listing failed",flush=True)
                self.send_error(400)
                return
            tools = tools[1:]
        if not tools:
            assert s.marker not in json.dumps(req)
            message = dict(role="assistant", content=None, tool_calls=[dict(id="call_original",
                type="function", function=dict(name=name, arguments=json.dumps(dict(path="fixture.txt"))))])
        else:
            if s.marker not in json.dumps(tools):
                print("Synthetic tool result did not contain fixture marker", flush=True)
                self.send_error(400)
                return
            s.verified = True
            message = dict(role="assistant", content="native-proof-"+s.kind)
        self.respond(dict(choices=[dict(message=message)]))


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=["hermes", "pi"])
    parser.add_argument("install")
    parser.add_argument("--python")
    parser.add_argument("--search", action="store_true")
    parser.add_argument("--rg")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Model) as server:
        server.marker = secrets.token_hex(12)
        server.key = secrets.token_hex(24)
        server.kind, server.verified = args.kind, False
        (Path(tmp)/"fixture.txt").write_text(server.marker)
        cfg = dict(kind=args.kind, install=args.install, workdir=tmp, search=args.search, allow_draft=True, trust_account=True,
                   model="gpt-4o-mini", url=f"http://127.0.0.1:{server.server_port}/v1")
        server.search = args.search
        if args.rg:
            cfg["rg"] = args.rg
        if args.python:
            cfg["python"] = args.python
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            if args.port is not None:
                import sys
                key = sys.stdin.readline().strip()
                cfg["port"] = args.port
                serve(cfg, key, server.key, sys.stdin)
            else:
                assert run(cfg, server.key, None, True) == "ready"
                answer = run(cfg, server.key, "Read fixture.txt", True)
                assert server.verified and "native-proof-"+args.kind in answer
                print(args.kind, "native search/list and read verified" if args.search else "native read verified")
                assert "DRAFT438" in run(cfg, server.key, "draft synthetic example", True)
                assert not (Path(tmp)/"draft.txt").exists()
                print(args.kind, "native scratch write verified")
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
