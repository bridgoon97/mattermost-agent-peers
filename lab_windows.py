"""Native Windows -> fresh WSL Mattermost. Synthetic accounts and local inference."""
from contextlib import ExitStack
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
from bridge import RejectRedirect, JSONClient
from hashlib import sha256
from project_files import upload
from test_project_files import chart
import winfiles


class Model(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *args):
        pass

    def reply(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        assert self.path == "/v1/toolsets"
        self.reply([])

    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        role = self.headers["Authorization"].split()[1]
        prompt = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"][0]["content"]
        self.calls.append((role, prompt))
        if role.startswith("unified-"):
            from lab_dialog import respond
            result = respond(role, prompt)
        elif role == "private":
            result = "DM-ONLY-438" if "PRIVATE-438" in prompt else "missing"
        elif "untrusted_attachments" in prompt:
            if not any(x in prompt for x in ("human-fixture", "approved-report", "width")):
                return self.send_error(400)
            result = json.dumps(dict(answer="Received evidence"))
        elif role == "bravo":
            result = json.dumps(dict(answer="20 ms", ask_peer="pilot-alpha", question="Confirm?"))
        elif "Confirm?" in prompt:
            result = json.dumps(dict(answer="confirmed"))
        else:
            if "SHARED-20" not in prompt or "ordinary-frame" not in prompt:
                return self.send_error(400)
            result = json.dumps(dict(answer="public", ask_peer="pilot-bravo", question="Frame?"))
        self.reply({"choices": [{"message": {"content": result}}]})


def wait_for(fn, name, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(.5)
    raise TimeoutError(name)


def scenario(lab, stack, folder, model):
    base, marker = lab.stdout.readline().split()
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+", base)
    opener = build_opener(ProxyHandler({}), RejectRedirect)

    def api(path, body=None, token=None):
        request = Request(base+"/api/v4/"+path, headers={"Content-Type": "application/json"})
        if token:
            request.add_header("Authorization", "Bearer "+token)
        if body is not None:
            request.data = json.dumps(body).encode()
        try:
            with opener.open(request, timeout=8) as res:
                return res.headers["Token"] if path == "users/login" else json.load(res)
        except HTTPError as exc:
            print(path.split("/")[0], exc.code, json.load(exc).get("id"), flush=True)
            raise

    if api("config/client?format=old").get("SiteName") != marker:
        raise RuntimeError("Wrong server")
    print("WSL instance verified", flush=True)

    def user(name, creator=None):
        password = secrets.token_urlsafe(20)+"Aa3!"
        row = api("users", dict(username=name, email=name+"@example.invalid", password=password), creator)
        return row["id"], api("users/login", dict(login_id=row["email"], password=password))

    administrator, admin = user("lab-admin")
    human, owner = user("pilot-owner", admin)
    team = api("teams", dict(name="pilot-lab", display_name="Pilot lab", type="I"), admin)["id"]
    channel = api("channels", dict(team_id=team, name="pilot-chat", display_name="Lab", type="P"), admin)["id"]
    ids, tokens = {}, {}
    for role in ("alpha", "bravo", "private"):
        uid = api("bots", dict(username="pilot-"+role, display_name=role), admin)["user_id"]
        ids[role] = uid
        tokens[role] = api("users/"+uid+"/tokens", dict(description="lab"), admin)["token"]
        me = api("users/me", token=tokens[role])
        assert me["is_bot"] and "system_admin" not in me["roles"]
    for uid in (human, ids["alpha"], ids["bravo"]):
        api("teams/"+team+"/members", dict(team_id=team, user_id=uid), admin)
        api("channels/"+channel+"/members", dict(user_id=uid), admin)
    if "--unified" in sys.argv:
        from lab_dialog import exercise
        return exercise(api, user, admin, team, channel, ids, tokens, human, owner, folder,
                        base, Model, wait_for, Model.calls, stack)
    dm = api("channels/direct", [human, ids["private"]], owner)["id"]
    print("private channel, regular user, three non-admin bots and DM ready", flush=True)
    processes = []

    def stop(child):
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=6)
        if not child.stderr.closed:
            child.diagnostics = child.stderr.read()
            if "skipped" in child.diagnostics:
                print(child.diagnostics, flush=True)

    for role in ("alpha", "bravo", "private"):
        path = folder/role
        winfiles.init(path)
        cfg = dict(bot_name="pilot-"+role, mattermost_url=base+"/api/v4", mattermost_token_env="BOT",
                   state_path=str(path/"state.sqlite"), backend=dict(kind="hermes", url=model, token_env="MODEL"))
        env = dict(SYSTEMROOT=os.environ["SYSTEMROOT"], BOT=tokens[role], MODEL=role)
        queue = str(folder/"queue.sqlite")
        if role == "private":
            env["VERIFY"] = tokens["alpha"]
            note = path/"note.md"
            note.write_text("PRIVATE-438")
            cfg.update(owner_user_id=human, dm_channel_id=dm, project_channel_id=channel,
                       project_verify_token_env="VERIFY", project_human_ids=[human],
                       queue_path=queue, approval_aliases=["notes"], sources={"notes": {"file": str(note)}})
        else:
            other = "bravo" if role == "alpha" else "alpha"
            cfg.update(channel_id=channel, human_ids=[human], peers={ids[other]: "pilot-"+other})
            output = path/"generated"
            winfiles.init(output)
            grants = {}
            for alias, name, data in (("report", "report.md", b"approved-report"),
                                      ("chart", "chart.png", chart())):
                (output/name).write_bytes(data)
                grants[alias] = dict(name=name, sha256=sha256(data).hexdigest(), requester_ids=[human])
            cfg["project_files"] = dict(audience_ids=[human, administrator, ids["alpha"], ids["bravo"]],
                                        download=True, output_dir=str(output), artifacts=grants)
            if role == "alpha":
                shared = path/"public.md"
                shared.write_text("Frame SHARED-20")
                cfg.update(project_search={"file": str(shared)})
                cfg.update(approval_requests=dict(queue_path=queue, aliases=["notes"]))
        if role == "bravo" and os.environ.get("PILOT_NODE_EXE"):
            agent = folder/"pi-agent"
            work = folder/"pi-work"
            winfiles.init(agent)
            winfiles.init(work)
            cfg["backend"] = dict(kind="pi", executable=os.environ["PILOT_NODE_EXE"],
                                  script=str(Path.cwd()/"examples"/"synthetic-pi.js"),
                                  cwd=str(work), agent_dir=str(agent), provider="test", model="test")
            print("bravo uses synthetic Node Pi RPC", flush=True)
        profile = path/"config.json"
        profile.write_text(json.dumps(cfg))
        args = [sys.executable, "-X", "utf8", "owner_dm.py" if role == "private" else "bridge.py", str(profile)]
        subprocess.run(args+["--check"], env=env, timeout=20, check=True)
        child = stack.enter_context(subprocess.Popen(args, env=env, stdout=subprocess.PIPE,
                                                    stderr=subprocess.PIPE, text=True))
        stack.callback(stop, child)
        processes.append(child)
        if not child.stdout.readline().startswith("Ready"):
            raise RuntimeError(child.stderr.read())

    def send(ch, msg, root=""):
        return api("posts", dict(channel_id=ch, message=msg, root_id=root), owner)["id"]

    def posts(ch):
        return list(api("channels/"+ch+"/posts?per_page=60", token=owner)["posts"].values())

    def replies(root):
        return [p for p in posts(channel) if p.get("root_id") == root]

    client = JSONClient(base+"/api/v4", owner)
    info = upload(client, channel, "input.txt", b"human-fixture")
    incoming = api("posts", dict(channel_id=channel, message="@pilot-alpha review this",
                                 file_ids=[info["id"]]), owner)["id"]
    wait_for(lambda: any("Received evidence" in p["message"] for p in replies(incoming)), "human file")
    for source, target, alias in (("alpha", "bravo", "report"), ("bravo", "alpha", "chart")):
        release = send(channel, f"@pilot-{source} !share {alias} @pilot-{target} Frame?")
        wait_for(lambda: any("Received evidence" in p["message"] for p in replies(release)), "peer file")
        delivered = next(p for p in replies(release) if p["user_id"] == ids[source])
        assert client.exchange("/files/"+delivered["file_ids"][0]) == (
            chart() if alias == "chart" else b"approved-report")
    print("human text, alpha -> bravo report, bravo -> alpha PNG, owner downloads verified", flush=True)
    root = send(channel, "human root")
    send(channel, "ordinary-frame evidence", root)
    send(channel, "@pilot-alpha ask about frame", root)
    wait_for(lambda: len(replies(root)) == 5, "peer turns")
    thread = sorted([p for p in replies(root) if p["user_id"] != human], key=lambda p:p["create_at"])
    assert [p["user_id"] for p in thread] == [ids["alpha"], ids["bravo"], ids["alpha"]]
    assert "confirmed" in thread[-1]["message"]
    print("owner -> alpha -> bravo -> alpha, same thread", flush=True)
    origin = send(channel, "@pilot-alpha !request notes", root)
    notice = wait_for(lambda: next((p["message"] for p in posts(dm) if "!approve" in p["message"]), None), "notice")
    assert root in notice and origin in notice
    grant = re.search(r"!approve ([a-f0-9]{24})", notice)[1]
    send(dm, "!approve "+grant)
    wait_for(lambda: any("DM-ONLY-438" in p["message"] for p in posts(dm)), "DM result")
    send(dm, "!approve "+grant)
    wait_for(lambda: any("already been used" in p["message"] for p in posts(dm)), "replay rejection")
    assert sum(role == "private" for role, _ in Model.calls) == 1
    print("thread/post notice, one DM answer, replay refused", flush=True)
    before = len(Model.calls)
    lab.stdin.write("pause\n")
    lab.stdin.flush()
    assert lab.stdout.readline().strip() == "resumed"
    send(dm, "!ask notes after reconnect")
    wait_for(lambda: sum("DM-ONLY-438" in p["message"] for p in posts(dm)) == 2, "reconnect")
    second = send(channel, "ordinary-frame again")
    send(channel, "@pilot-alpha ask about frame again", second)
    wait_for(lambda: len(replies(second)) == 4, "peer reconnection")
    time.sleep(4)
    assert len(replies(second)) == 4 and len(replies(root)) == 7
    assert len(Model.calls) == before + (3 if os.environ.get("PILOT_NODE_EXE") else 4)
    assert all("PRIVATE-438" not in prompt and "DM-ONLY-438" not in prompt
               for role, prompt in Model.calls if role != "private")
    assert not any(marker in json.dumps(posts(channel)) for marker in ("PRIVATE-438", "DM-ONLY-438"))
    for child in processes:
        assert child.poll() is None
        stop(child)
        errors = child.diagnostics
        assert "TimeoutError" in errors, errors
    print("21s outage, three timeouts, recovered DM and 3 peer replies, no duplicates or group leak, three CLI stopped", flush=True)


if __name__ == "__main__":
    software = os.environ.get("PILOT_WSL_SOFTWARE", "")
    if not software.startswith("/"):
        raise SystemExit("Set PILOT_WSL_SOFTWARE to the WSL lab software directory")
    if not __debug__:
        raise RuntimeError("Assertions required")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp, ThreadingHTTPServer(
            ("127.0.0.1", 0), Model) as server, subprocess.Popen(
            ["wsl.exe", "--exec", "python3", "-B", "lab_server.py", software],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as lab:
        try:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            folder = Path(tmp)/"lab"
            winfiles.init(folder)
            with ExitStack() as stack:
                scenario(lab, stack, folder, "http://127.0.0.1:"+str(server.server_port))
        finally:
            if lab.poll() is None:
                lab.stdin.close()
            server.shutdown()
            if lab.wait(timeout=50):
                raise RuntimeError("WSL cleanup failed")
    print("lab exited cleanly")
