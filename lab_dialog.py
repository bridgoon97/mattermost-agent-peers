"""Synthetic unified CLI exercise, called only inside the disposable Mattermost lab."""
import json
import threading
from http.server import ThreadingHTTPServer
import os
import subprocess
import sys
import time

from bridge import JSONClient
from dialog import INSTRUCTIONS
from project_files import upload
import winfiles


def respond(role, prompt):
    if "SYNTHETIC-WORKING-438" in prompt:
        time.sleep(4)
    from owner_files import PLAN
    if prompt.startswith(PLAN):
        data = json.loads(prompt[len(PLAN):])
        if data["question"] != "\u8fd9\u4e2a\u4ed3\u5e93\u7684\u5bfc\u5165\u6a21\u5757\u5728\u54ea\u91cc":
            return '{"skip":true}'
        trace = data["observations"]
        if not trace:
            return json.dumps(dict(tool=dict(op="search", path="repo", term="parse_upload")))
        last = trace[-1]["untrusted_result"]
        if trace[-1]["request"]["op"] == "read":
            assert "MODULE438" in last
            return '{"answer":"module-found-438"}'
        if "target.py" in last:
            return json.dumps(dict(tool=dict(op="read", path="repo/"+last.splitlines()[-1], first=1, last=3)))
        return json.dumps(dict(tool=dict(op="next", token=last.split()[1])))
    if "PRIVATE-438" in prompt:
        return "Approved confidential response"
    data = json.loads(prompt[len(INSTRUCTIONS):]) if prompt.startswith(INSTRUCTIONS) else {}
    if "untrusted_owner_text" in data:
        return json.dumps({"answer": "summary-"+data["untrusted_owner_text"]})
    if data.get("session") == "bot":
        question = data["question"]
        if question == "clarify-size":
            return json.dumps({"answer": "size-20"})
        if question == "size-20":
            return json.dumps({"answer": "peer-final"})
        return json.dumps({"answer": "clarify-size", "continue": True})
    if "untrusted_attachments" in data:
        return json.dumps({"answer": "attachment-ok"})
    if data.get("question") == "review-preference":
        return json.dumps({"answer": "recovered-unit" if "UNIT-MM" in prompt else "no-unit"})
    return json.dumps({"answer": "accepted"})


def exercise(api, user, admin, team, channel, ids, tokens, human, owner, folder,
             base, handler, wait_for, calls, stack):
    admin_id = api("users/me", token=admin)["id"]
    colleague, other_token = user("lab-colleague", admin)
    api("teams/"+team+"/members", dict(team_id=team, user_id=colleague), admin)

    def dm(a, b, token):
        return api("channels/direct", [a, b], token)["id"]

    personal = dm(human, ids["alpha"], owner)
    other = dm(colleague, ids["alpha"], other_token)
    beta = dm(human, ids["bravo"], owner)
    peer = dm(ids["alpha"], ids["bravo"], tokens["alpha"])

    def launch(role, native=None):
        path = folder/role
        if not path.exists():
            winfiles.init(path)
        opposite = "bravo" if role == "alpha" else "alpha"
        cfg = dict(bot_name="pilot-"+role, mattermost_url=base+"/api/v4", mattermost_token_env="BOT",
                   backend=dict(kind="hermes", model="lab"), state_dir=str(path),
                   owner=dict(user_id=human, channel_id=personal if role == "alpha" else beta),
                   direct=[dict(kind="bot", username="pilot-"+opposite,
                                user_id=ids[opposite], channel_id=peer)])
        if role == "bravo":
            public = path/"peer-reports"
            public.mkdir(exist_ok=True)
            (public/"peer.py").write_text("PEER438")
            cfg["direct"][0]["read_roots"] = {"peer": str(public)}
        if role == "alpha":
            docs = path/"fixtures"
            (docs/"sub").mkdir(parents=True, exist_ok=True)
            (docs/"one.txt").write_text("ONE438")
            (docs/"sub"/"two.md").write_text("TWO438")
            cfg["owner"]["read_roots"] = [str(docs)]
            note = path/"private.md"
            note.write_text("PRIVATE-438")
            cfg["owner"].update(sources={"notes": {"file": str(note)}},
                                files=dict(download=True, audience_ids=[human, ids[role]]))
            repo = path/"repo"
            (repo/"src").mkdir(parents=True, exist_ok=True)
            for i in range(100):
                (repo/"src"/f"example{i:03}.py").write_text("value = 0")
            (repo/"src"/"target.py").write_text("def parse_upload(): return 'MODULE438'")
            visitor = path/"visitor"
            visitor.mkdir(exist_ok=True)
            (visitor/"sample.js").write_text("VISITOR438")
            cfg["direct"].append(dict(kind="human", user_id=colleague, channel_id=other,
                                      read_roots={"shared": str(visitor)}))
            cfg["project"] = dict(channel_id=channel, human_ids=[human, admin_id],
                                  peers={ids["bravo"]: "pilot-bravo"}, read_roots={"repo": str(repo)},
                                  approval_requests=dict(aliases=["notes"]),
                                  project_memory=dict(project="lab", curator_ids=[human],
                                                      ttl_seconds=3600, automatic=True))
            if "--project-scope" in sys.argv:
                cfg["project"].update(auto_follow=True,reference_catalog={"repo":"Synthetic approved reference"})
            if "--permissions" in sys.argv:
                extra=path/"permission-fixtures"
                extra.mkdir(exist_ok=True);(extra/"granted.txt").write_text("SYNTHETIC-GRANT-438")
                cfg["project"].update(addressing={human:"all"},temporary_read_roots={"extra":str(extra)},allow_temporary_addressing=True)
        env = dict(SYSTEMROOT=os.environ["SYSTEMROOT"], BOT=tokens[role])
        for index, route in enumerate([cfg["owner"], *cfg["direct"]] + ([cfg["project"]] if "project" in cfg else [])):
            server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), handler))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
            key = "MODEL_"+str(index)
            env[key] = "unified-"+role+"-"+str(index)
            if "--queue" in sys.argv:
                route["task_queue"] = True
                route["status_updates"] = "reaction"
            if "--reaction" in sys.argv:
                route["status_updates"] = "reaction"
            elif "--status" in sys.argv:
                route["status_updates"] = True
            route["runtime"] = dict(url="http://127.0.0.1:"+str(server.server_port), token_env=key)
        if native:
            kind, port, env["WORKER_KEY"] = native
            cfg["owner"]["owner_harness"] = dict(kind=kind, url=f"http://127.0.0.1:{port}",
                token_env="WORKER_KEY", search=True, allow_draft=True, routing="natural", trust_account=True)
        config = path/"config.json"
        config.write_text(json.dumps(cfg))
        args = [sys.executable, "-X", "utf8", "unified.py", str(config)]
        subprocess.run(args+["--check"], env=env, check=True, timeout=30)
        proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, text=True)
        stack.callback(stop, proc)
        assert proc.stdout.readline().startswith("Ready")
        time.sleep(2)  # allow first poll across guest/host clocks before sending
        return proc

    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=8)
        proc.stdout.close()

    def posts(ch, token):
        return api("channels/"+ch+"/posts?per_page=60", token=token)["posts"]

    def send(ch, text, token=owner, files=None):
        payload=dict(channel_id=ch, message=text, file_ids=files or [])
        if "--client-props" in sys.argv:
            payload["props"]={"current_team_id":team,"disable_group_highlight":True}
        row=api("posts",payload,token)
        if "--client-props" in sys.argv:
            assert all(row["props"].get(k)==v for k,v in payload["props"].items())
        return row

    def ask(ch, text, token=owner, files=None):
        before = set(posts(ch, token))
        send(ch, text, token, files)
        return wait_for(lambda: next((p["message"] for i, p in posts(ch, token).items()
                                      if i not in before and p["user_id"] == ids["alpha"]
                                      and not (p.get("props") or {}).get("peers_status_v1")), None), text)

    if "--native" in sys.argv:
        import secrets
        from pathlib import Path
        install = Path(os.environ["LAB_HERMES_INSTALL"])
        for kind, cmd in [
                ("hermes", [sys.executable, "-X", "utf8", "lab_native.py", "hermes", str(install),
                            "--python", str(install/"venv/Scripts/python.exe")]),
                ("pi", ["wsl.exe", "--exec", "python3", "-B", "lab_native.py", "pi", "/usr/local/bin/pi"])]:
            key = secrets.token_hex(32)
            cmd.append("--search")
            if kind == "hermes":
                cmd.extend(["--rg", os.environ["LAB_RG"]])
            with subprocess.Popen(cmd+["--port", "0"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True) as harness:
                try:
                    harness.stdin.write(key+"\n")
                    harness.stdin.flush()
                    ready = harness.stdout.readline().split()
                    assert ready[0] == "Ready"
                    time.sleep(2)
                    client = launch("alpha", (kind, int(ready[1]), key))
                    question = "\u8bf7\u544a\u8bc9\u6211 fixture.txt \u91cc\u7684\u5185\u5bb9"
                    assert "native-proof" not in ask(other, question, other_token)
                    assert "native-proof" not in ask(channel, "@pilot-alpha "+question)
                    previous = set(posts(personal, owner))
                    send(personal, question)
                    wait_for(lambda: any("native-proof-"+kind in p["message"]
                                         for p in posts(personal, owner).values()), "native "+kind, 100)
                    send(personal, "\u8bf7\u8d77\u8349 \u4e00\u4efd\u5408\u6210\u62a5\u544a")
                    wait_for(lambda: any("DRAFT438" in p["message"] and i not in previous
                                         for i,p in posts(personal, owner).items()), "draft "+kind, 100)
                    assert "native-proof" not in ask(personal, "!memory")
                    assert "DRAFT438" not in json.dumps(posts(other, other_token))
                    assert "DRAFT438" not in json.dumps(posts(channel, owner))
                    stop(client)
                    print(kind, "owner native search/list, read and verified scratch write via Mattermost", flush=True)
                finally:
                    harness.stdin.close()
                    harness.wait(timeout=100)
        return
    alpha = launch("alpha")
    if "--queue" in sys.argv:
        from progress import WORKING_EMOJI
        from task_queue import EMOJI
        first=send(channel,"@pilot-alpha SYNTHETIC-WORKING-438 queue root")
        def has_reaction(p,emoji):
            return any(r.get("user_id")==ids["alpha"] and r.get("emoji_name")==emoji for r in (api("posts/"+p["id"]+"/reactions",token=owner) or []))
        wait_for(lambda:has_reaction(first,WORKING_EMOJI),"queue first working",30)
        def add(text):return api("posts",dict(channel_id=channel,root_id=first["id"],message="@pilot-alpha "+text,
                props={"current_team_id":team,"disable_group_highlight":True}),owner)
        canceled=add("SYNTHETIC-CANCELED-438")
        third=add("SYNTHETIC-WORKING-438 third")
        fourth=add("SYNTHETIC-FOURTH-438")
        add("取消任务 "+canceled["id"])
        wait_for(lambda:has_reaction(fourth,EMOJI),"queued fourth visible",30)
        wait_for(lambda:any(canceled["id"] in p["message"] and "Canceled queued task" in p["message"] for p in posts(channel,owner).values()),"cancel acknowledgement",30)
        wait_for(lambda:has_reaction(third,WORKING_EMOJI),"third working after first",30)
        wait_for(lambda:has_reaction(fourth,WORKING_EMOJI),"fourth working after third",30)
        wait_for(lambda:not has_reaction(fourth,WORKING_EMOJI) and not has_reaction(fourth,EMOJI),"fourth settled",30)
        assert not any('"question": "SYNTHETIC-CANCELED-438"' in prompt for _,prompt in calls)
        assert not has_reaction(canceled,EMOJI)
        print("real durable FIFO queued/working marker order, canceled own pending task, and no canceled inference verified",flush=True)
        return
    if "--project-scope" in sys.argv:
        first=send(channel,"@pilot-alpha synthetic question")
        def following(text,expect=True):
            prior=set(posts(channel,owner));payload=dict(channel_id=channel,root_id=first["id"],message=text,
                props={"current_team_id":team,"disable_group_highlight":True})
            api("posts",payload,owner)
            if expect: return wait_for(lambda: next((p["message"] for i,p in posts(channel,owner).items() if i not in prior and p["user_id"]==ids["alpha"] and p.get("root_id")==first["id"]),None),"project follow",30)
            before=len(calls);time.sleep(5);assert len(calls)==before
        wait_for(lambda: any(p["user_id"]==ids["alpha"] and p.get("root_id")==first["id"] for p in posts(channel,owner).values()),"first explicit reply",30)
        assert "accepted" in following("natural synthetic followup")
        following("explicitly ask @pilot-bravo",False)
        following("ambiguous followup",False)
        assert "repo" in ask(channel,"@pilot-alpha list-references")
        print("real same-actor no-mention followup, other-bot suppression and scoped catalog verified with client props",flush=True)
        return
    if "--reaction" in sys.argv:
        from progress import WORKING_EMOJI
        src=send(personal,"SYNTHETIC-WORKING-438")
        api("reactions",dict(user_id=human,post_id=src["id"],emoji_name=WORKING_EMOJI),owner)
        def actors():
            return {r["user_id"] for r in (api("posts/"+src["id"]+"/reactions",token=owner) or []) if r["emoji_name"]==WORKING_EMOJI}
        wait_for(lambda: ids["alpha"] in actors(),"real working reaction",30)
        wait_for(lambda: any(p["user_id"]==ids["alpha"] and p["create_at"]>=src["create_at"] for p in posts(personal,owner).values()),"real response",30)
        wait_for(lambda: actors()=={human},"only own working reaction removed",30)
        assert not any((p.get("props") or {}).get("peers_status_v1") for p in posts(personal,owner).values())
        # Test the same typing endpoint with the real bot token; a non-2xx
        # simply means this server/version does not support a transient signal.
        try:
            JSONClient(base+"/api/v4",tokens["alpha"]).exchange("/users/"+ids["alpha"]+"/typing",json.dumps(dict(channel_id=personal,parent_id="")).encode())
            print("real Mattermost typing REST accepted",flush=True)
        except OSError as error:
            print("typing REST unavailable on this server",getattr(error,"code",None),flush=True)
        print("real working reaction visible during model call; only own removed, no status posts",flush=True)
        docs=folder/"alpha"/"fixtures"/"paging";docs.mkdir(exist_ok=True)
        for i in range(60): (docs/f"page{i:02}.py").write_text("synthetic")
        first=ask(personal,f'list "{docs}"');second=ask(personal,"\u4e0b\u4e00\u9875")
        import re
        assert "\u4e0b\u4e00\u9875" in first and first!=second
        assert not re.search(r"\b[0-9a-f]{20}\b",first+second)
        assert "page" in first and "page" in second
        print("real owner token-free continuation verified with client props",flush=True)
    if "--permissions" in sys.argv:
        import re
        if "--client-props" in sys.argv:
            docs=folder/"alpha"/"fixtures"
            assert "one.txt" in ask(personal,f'list "{docs}"')
            print("real owner directory list with web/desktop client metadata verified",flush=True)
        ask_text="@pilot-alpha request permission extra 15"
        source=send(channel,ask_text)
        before=set(posts(personal,owner))
        preview=wait_for(lambda: next((p["message"] for p in posts(personal,owner).values()
            if p["user_id"]==ids["alpha"] and "Permission preview" in p["message"]),None),"private grant preview",30)
        assert "exact recipients" in preview and source["id"] in preview
        match=re.search(r"confirm grant ([a-f0-9]{24}) ([a-f0-9]{16})",preview);assert match
        rid,nonce=match.groups()
        assert "Thread grant active" in ask(personal,"confirm grant "+rid+" "+nonce)
        def thread_ask(text,root):
            before=set(posts(channel,owner))
            payload=dict(channel_id=channel,root_id=root,message=text)
            if "--client-props" in sys.argv: payload["props"]={"current_team_id":team,"disable_group_highlight":True}
            row=api("posts",payload,owner)
            if "--client-props" in sys.argv: assert row["props"].get("current_team_id")==team
            return wait_for(lambda: next((p["message"] for ident,p in posts(channel,owner).items() if ident not in before
                and p["user_id"]==ids["alpha"] and p.get("root_id")==root),None),"scoped thread reply",30)
        assert "accepted" in thread_ask("@pilot-alpha use grant extra read extra/granted.txt",source["id"])
        assert any("SYNTHETIC-GRANT-438" in prompt for _,prompt in calls)
        if "--reaction" in sys.argv:
            calls_before=len(calls)
            assert "No confirmed grant read" in ask(channel,"@pilot-alpha use grant extra read extra/granted.txt")
            assert len(calls)==calls_before
            print("real cross-thread grant denied without model inference",flush=True)
        assert "Revoked" in ask(personal,"revoke grant "+rid)
        before=len(calls)
        assert "No confirmed grant read" in thread_ask("@pilot-alpha use grant extra read extra/granted.txt",source["id"])
        assert len(calls)==before
        audit=ask(personal,"permission audit")
        assert rid in audit and "revoke" in audit and "SYNTHETIC-GRANT-438" not in audit
        print("real unified owner DM preview, scoped grant read, revocation denial, and owner-only audit verified",flush=True)
        return
    launch("bravo")
    # Real Mattermost ordered-page boundary, with inert, unmentioned synthetic posts.
    from transport import read_window
    # Use the actual server timestamp: WSL guest and Windows clocks can differ.
    sent = [send(channel, "synthetic paged background note " + str(i)) for i in range(65)]
    cutoff = min(p["create_at"] for p in sent)
    burst = {p["id"] for p in sent}
    rows = read_window(JSONClient(base+"/api/v4", tokens["alpha"]), channel, cutoff, cutoff)
    assert burst <= {p["id"] for p in rows}
    print("real 65-post bounded cursor window verified; unmentioned notes remain inert", flush=True)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(ask, personal, "unit = UNIT-MM")
        second = pool.submit(ask, other, "colleague = TEAM-ONLY", other_token)
        assert "accepted" in first.result() and "accepted" in second.result()
    assert "no-unit" in ask(other, "review-preference", other_token)
    assert "accepted" in ask(channel, "@pilot-alpha window = PROJECT-20")
    assert "accepted" in ask(channel, "@pilot-alpha another question")
    if "--status" in sys.argv:
        from progress import CAPTIONS
        for ch, token in [(personal, owner),(channel,owner)]:
            wait_for(lambda: any((p.get("props") or {}).get("peers_status_v1") is True and
                                 p["message"] == CAPTIONS["complete"] and p.get("edit_at")
                                 for p in posts(ch,token).values()), "verified status edit", 20)
        print("real Mattermost REST status edits verified in owner and project routes", flush=True)
    assert "PROJECT-20" in calls[-1][1]
    assert "UNIT-MM" not in calls[-1][1]
    docs = folder/"alpha"/"fixtures"
    read = f'\u8bfb\u53d6 "{docs / "one.txt"}" summarize'
    assert "summary-ONE438" in ask(personal, read)
    assert "ONE438" not in ask(other, read, other_token)
    assert "VISITOR438" in ask(other, "read shared/sample.js", other_token)
    assert "module-found-438" in ask(channel, "@pilot-alpha \u8fd9\u4e2a\u4ed3\u5e93\u7684\u5bfc\u5165\u6a21\u5757\u5728\u54ea\u91cc")
    assert all("MODULE438" not in prompt for role, prompt in calls if role != "unified-alpha-3")
    assert any('"op": "next"' in prompt and "MODULE438" in prompt for _, prompt in calls)
    print("isolated visitor and autonomous repository search/read verified", flush=True)
    assert "one.txt" in ask(personal, f'\u5217\u51fa "{docs}"')
    assert "one.txt" in ask(personal, f'\u641c\u7d22 "{docs}" ONE438')
    stop(alpha)
    launch("alpha")
    assert "recovered-unit" in ask(personal, "review-preference")
    assert "UNIT-MM" in ask(personal, "!memory")
    assert "PROJECT-20" not in calls[-1][1] and "TEAM-ONLY" not in calls[-1][1]
    assert "ONE438" not in calls[-1][1] and "one.txt" not in calls[-1][1]
    assert "summary-TWO438" in ask(personal, f'\u8bfb\u53d6 "{docs / "sub" / "two.md"}"')
    assert sum("one.txt" in p["message"] for p in posts(personal, owner).values()
               if p["user_id"] == ids["alpha"]) == 2
    assert sum("ONE438" in prompt for _, prompt in calls) == 1
    assert "ONE438" not in json.dumps(posts(other, other_token))
    print("owner browse, two file reads, restart and colleague exclusion verified", flush=True)
    ask(personal, "!reset")
    assert "no-unit" in ask(personal, "review-preference")
    print("restart, automatic notes, reset and concurrent DM/project separation verified", flush=True)
    file_id = upload(JSONClient(base+"/api/v4", owner), personal, "question.txt", b"synthetic")["id"]
    assert "attachment-ok" in ask(personal, "review this", files=[file_id])
    send(channel, "@pilot-alpha !request notes")
    notice = wait_for(lambda: next((p["message"] for p in posts(personal, owner).values()
                                   if "!approve" in p["message"]), None), "approval")
    grant = notice.split("!approve ")[1][:24]
    send(other, "!approve "+grant, other_token)
    assert "Approved confidential" in ask(personal, "!approve "+grant)
    assert "already been used" in ask(personal, "!approve "+grant)
    assert "confidential" not in json.dumps(posts(other, other_token))
    assert "confidential" not in json.dumps(posts(channel, owner))
    assert all("MODULE438" not in prompt for role, prompt in calls if "Route-local source" not in prompt)
    print("one-token owner-only approval, replay denial and DM attachment verified", flush=True)
    ask(personal, "!consult @pilot-bravo measure")
    try:
        wait_for(lambda: any("peer-final" in p["message"] for p in posts(personal, owner).values()), "peer final", 60)
    except TimeoutError:
        print("Peer step trace", [(p["props"].get("dialog_step"), p["props"].get("dialog_done"))
                                   for p in posts(peer, tokens["alpha"]).values()])
        raise
    time.sleep(4)
    turns = posts(peer, tokens["alpha"])
    assert len([p for p in turns.values() if not (p.get("props") or {}).get("peers_status_v1")]) == 4
    ask(personal, "!consult @pilot-bravo read peer/peer.py")
    wait_for(lambda: any("summary-PEER438" in p["message"] for p in posts(personal, owner).values()),
             "bounded direct bot source response", 45)
    print("approved bot route file verified", flush=True)
    assert all("PRIVATE-438" not in prompt and "UNIT-MM" not in prompt for _, prompt in calls
               if '"session": "bot"' in prompt)
    print("bot DM seed, clarification, detail, final, bounded stop verified", flush=True)
