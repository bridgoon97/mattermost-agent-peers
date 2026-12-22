"""One disposable owner harness. Launched by native_service with a clean environment."""
import json
import os
from pathlib import Path
import subprocess
import sys


def hermes(cfg, text):
    # Import only from the selected installation in an isolated interpreter.
    sys.path.insert(0, cfg["install"])
    from hermes_cli import __version__
    if __version__ != "0.21.0":
        raise ValueError("Unvalidated Hermes version")
    from run_agent import AIAgent
    from toolsets import create_custom_toolset
    create_custom_toolset("owner_read", "Owner native files", tools=cfg["tools"])
    agent = AIAgent(model=cfg["model"], provider="custom", api_mode="chat_completions",
                    base_url=cfg["url"], api_key=os.environ["MODEL_KEY"],
                    enabled_toolsets=["owner_read"], quiet_mode=True, max_iterations=6,
                    skip_context_files=True, skip_memory=True, skip_background_review=True,
                    save_trajectories=False, checkpoints_enabled=False)
    if agent.valid_tool_names != set(cfg["tools"]):
        raise ValueError("Hermes toolset mismatch: "+repr(agent.valid_tool_names))
    if text is None:
        return "ready"
    result = agent.run_conversation(user_message=text)
    if result.get("error") or result.get("failed"):
        raise ValueError("Hermes turn failed")
    return result["final_response"]


def pi(cfg, text):
    home = Path(os.environ["PI_CODING_AGENT_DIR"])
    home.mkdir()
    provider = dict(baseUrl=cfg["url"], api="openai-completions", apiKey="$MODEL_KEY",
                    models=[dict(id=cfg["model"], name="Owner model")])
    (home/"models.json").write_text(json.dumps(dict(providers={"localowner": provider})))
    cmd = [cfg["install"]]
    if cfg["install"].endswith(".js"):
        cmd.insert(0, cfg["node"])
    if subprocess.check_output(cmd+["--version"], timeout=12).strip() != b"0.84.4":
        raise ValueError("Unvalidated Pi version")
    if text is None:
        return "ready"
    args = ["-p", "--no-session", "--no-extensions", "--no-skills", "--no-context-files",
            "--no-approve", "--no-prompt-templates", "--no-themes", "--provider", "localowner",
            "--model", cfg["model"], "--tools", ",".join(cfg["tools"])]
    # Replace this process on POSIX so the service owns the actual CLI lifetime.
    if os.name != "nt":
        os.execv(cmd[0], cmd+args)
    subprocess.run(cmd+args, check=True)
    return None


if __name__ == "__main__":
    cfg = json.loads(os.environ.pop("RUN_CONFIG"))
    if cfg["kind"] == "hermes":
        from contextlib import redirect_stdout
        with redirect_stdout(sys.stderr):
            answer = hermes(cfg, sys.stdin.read() if cfg["ask"] else None)
    else:
        answer = pi(cfg, True if cfg["ask"] else None)
    if answer is not None:
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("Empty answer")
        print(answer.strip())
