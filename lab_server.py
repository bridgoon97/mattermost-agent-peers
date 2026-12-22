"""Disposable WSL lab. No connection to an existing server or database."""
import json
import os
from pathlib import Path
import getpass
import secrets
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler




def start(root, base):
    pg = base / "pgroot/usr/lib/postgresql/16/bin"
    env = dict(PATH="/usr/bin:/bin", HOME=str(root), TMPDIR=str(root), LANG="C.UTF-8",
               LD_LIBRARY_PATH=str(base / "pgroot/usr/lib/x86_64-linux-gnu"))
    shutil.copyfile(base / "mattermost/bin/mattermost", root/"mattermost")
    (root/"mattermost").chmod(0o700)
    for assets in ("i18n", "templates"):
        shutil.copytree(base/"mattermost"/assets, root/assets, symlinks=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    # A private directory and Unix-only listener isolate this PostgreSQL cluster.
    subprocess.run([pg/"initdb", "-D", "db", "-A", "trust", "--no-locale", "-E", "UTF8"],
                   check=True, env=env, cwd=root, stdout=subprocess.DEVNULL)
    subprocess.run([pg/"pg_ctl", "-D", "db", "-l", "pg.log", "-o",
                    f"-p {port} -k {root} -c listen_addresses=''", "-w", "start"],
                   check=True, cwd=root, env=env, stdout=subprocess.DEVNULL)
    try:
        marker = secrets.token_hex(12)
        cfg = {
            "ServiceSettings": {"SiteURL": url, "ListenAddress": f"127.0.0.1:{port}",
                                "EnableBotAccountCreation": True, "EnableUserAccessTokens": True,
                                "EnableLocalMode": False, "EnableDeveloper": False,
                                "EnablePostUsernameOverride": False},
            "SqlSettings": {"DriverName": "postgres",
                            "DataSource": f"postgres://{getpass.getuser()}@/postgres?host={root}&port={port}&sslmode=disable"},
            "PluginSettings": {"Enable": False, "EnableMarketplace": False,
                               "AutomaticPrepackagedPlugins": False},
            "LogSettings": {"EnableConsole": True, "EnableFile": False, "ConsoleLevel": "ERROR"},
            "FileSettings": {"Directory": str(root/"files")},
            "EmailSettings": {"SendEmailNotifications": False, "RequireEmailVerification": False},
            "TeamSettings": {"SiteName": marker, "EnableOpenServer": False, "EnableTeamCreation": True},
            "DiagnosticsSettings": {"EnableDiagnostics": False},
            "SupportSettings": {"EnableAskCommunityLink": False},
            "AnnouncementSettings": {"EnableBanner": False},
            "NativeAppSettings": {"AppDownloadLink": ""},
            "ExperimentalSettings": {"EnableRemoteClusterService": False},
        }
        config = root/"config.json"
        config.write_text(json.dumps(cfg))
        env.update(MM_SERVICESETTINGS_ENABLEDEVELOPER="false", MM_LOGSETTINGS_ENABLEDIAGNOSTICS="false",
                   HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
        with (root/"server.log").open("wb") as log, subprocess.Popen(
                [root/"mattermost", "--config", config, "server"], cwd=root, env=env,
                stdout=log, stderr=log) as server:
            try:
                client = build_opener(ProxyHandler({}))
                for _ in range(85):
                    if server.poll() is not None:
                        break
                    try:
                        with client.open(url+"/api/v4/system/ping", timeout=1) as r:
                            if json.load(r)["status"] == "OK":
                                break
                    except OSError:
                        time.sleep(.2)
                else:
                    raise TimeoutError((root/"server.log").read_text()[-1500:])
                if server.poll() is not None:
                    raise RuntimeError((root/"server.log").read_text()[-1400:])
                print(url, marker, flush=True)
                import select
                if select.select([sys.stdin], [], [], 240)[0] and sys.stdin.readline().strip() == "pause":
                    server.send_signal(signal.SIGSTOP)
                    try:
                        time.sleep(21)
                    finally:
                        server.send_signal(signal.SIGCONT)
                    print("resumed", flush=True)
                    if select.select([sys.stdin], [], [], 120)[0]:
                        sys.stdin.readline()
            finally:
                server.terminate()
                try:
                    server.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    server.kill()
    finally:
        subprocess.run([pg/"pg_ctl", "-D", "db", "-m", "fast", "-w", "stop"],
                       check=True, cwd=root, env=env, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    if sys.platform != "linux" or not os.getuid():
        raise SystemExit("Requires non-root Linux")
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit("Expected an absolute WSL lab software directory")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="peers-", dir="/tmp") as lab:
        start(Path(lab), Path(sys.argv[1]))
