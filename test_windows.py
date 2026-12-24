import os
from pathlib import Path
import sys
import tempfile
import unittest

import portable
from owner_dm import Sources


@unittest.skipUnless(os.name == "nt", "Windows native file and pipe tests")
class WindowsTests(unittest.TestCase):
    def setUp(self):
        import winfiles
        self.win = winfiles
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.profile = self.root / "private"
        winfiles.init(self.profile)

    def test_profile_native_process_gate(self):
        import readonly_profile
        with self.assertRaises(ValueError):
            readonly_profile.PiReader(dict(node="D:/Synthetic/node.exe", sdk="D:/Synthetic/sdk"))

    def test_lock_and_restart(self):
        path = self.profile / "state.db"
        lock, db = portable.state(path)
        with self.assertRaises(OSError):
            portable.state(path)
        db.execute("create table seen(k)")
        db.close()
        lock.close()
        lock, db = portable.state(path)
        self.assertEqual(db.execute("select * from seen").fetchall(), [])
        db.close()
        lock.close()

    def test_reject_shared_parent_and_config(self):
        with self.assertRaises(ValueError):
            portable.state(self.root / "bad.db")
        bad = self.root / "config.json"
        bad.write_text("{}")
        with self.assertRaises(ValueError):
            portable.config_text(bad)

    def test_paths(self):
        for name in (r"\\server\share\x.txt", r"\\?\C:\x.txt", r"\\.\NUL",
                     r"C:rel.txt", r"C:\dir\..\x.txt", r"C:\file:ads.txt",
                     r"C:\con.txt", r"C:\dir.\x.txt", r"C:\short~1\x.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.win.native(Path(name))
        for name in ("D:other.txt", "bad:ads.txt", "NUL.md", "../other.txt"):
            with self.assertRaises(ValueError):
                Sources({"a": {"directory": str(self.profile), "files": [name]}})

    def test_junction_and_pinned_read(self):
        import _winapi
        file = self.profile / "note.md"
        file.write_text("synthetic")
        link = self.root / "junction"
        _winapi.CreateJunction(str(self.profile), str(link))
        self.addCleanup(link.rmdir)
        with self.assertRaises(OSError):
            self.win.read_bytes(link / file.name, 20)
        from owner_files import Browser
        import readonly_profile
        import hashlib
        browser = Browser({"docs": str(self.root)})
        skill = dict(path="docs/junction/note.md", description="Synthetic",
                     sha256=hashlib.sha256(b"synthetic").hexdigest())
        with self.assertRaises((OSError, ValueError)):
            readonly_profile.Profile(browser, dict(mode="read_only", skills={"review": skill}))
        with self.win.opened(file, read=True):
            with self.assertRaises(OSError):
                file.rename(self.profile / "other.md")

    def test_stalled_child_and_output_cap(self):
        script = self.profile / "stub.py"
        argv = [str(Path(sys._base_executable).resolve()), str(script), "--mode", "rpc"]
        env = {"SYSTEMROOT": os.environ["SYSTEMROOT"], "PI_CODING_AGENT_DIR": str(self.profile)}
        for code, error, timeout in (("import time; time.sleep(30)", TimeoutError, .5),
                                     ("print('a'*4096)", ValueError, 5)):
            script.write_text(code)
            with self.assertRaises(error), portable.pi_stream(
                    argv, self.profile, env, b"x" * (100000 if timeout < 1 else 1),
                    1024, False, timeout) as stream:
                list(stream)

    @unittest.skipUnless(os.environ.get("PILOT_NODE_EXE"), "Optional explicit Node runtime")
    def test_node_rpc(self):
        from bridge import Pi
        script = self.profile / "synthetic rpc.js"
        script.write_text("""
const readline = require('node:readline');
readline.createInterface({input:process.stdin}).once('line', line => {
  const req = JSON.parse(line);
  if (!process.argv.includes('--no-tools') || req.message !== 'x & echo test') process.exit(2);
  const send = x => console.log(JSON.stringify(x));
  send({type:'response',id:req.id,success:true});
  send({type:'message_end',message:{role:'assistant',content:[{type:'text',text:'ok'}]}});
  send({type:'agent_settled'});
});
""")
        agent = self.root / "agent"
        self.win.init(agent)
        cfg = dict(executable=os.environ["PILOT_NODE_EXE"], script=str(script),
                   provider="dummy", model="dummy", cwd=str(self.profile), agent_dir=str(agent))
        self.assertEqual(Pi(cfg).ask("x & echo test"), "ok")
        with self.assertRaises(ValueError):
            Pi(dict(cfg, executable=str(self.profile / "pi.cmd")))

    def test_hardlinked_database_and_sidecar(self):
        path = self.profile / "state.db"
        file = self.profile / "innocent.txt"
        file.write_text("untouched")
        os.link(file, path)
        with self.assertRaises(ValueError):
            portable.state(path)
        path.unlink()
        os.link(file, self.profile / "state.db-journal")
        with self.assertRaises(ValueError):
            portable.state(path)
        self.assertEqual(file.read_text(), "untouched")

    def test_symlink_if_permitted(self):
        file = self.profile / "original.md"
        file.write_text("synthetic")
        link = self.profile / "redirect.md"
        try:
            link.symlink_to(file)
        except OSError as exc:
            if exc.winerror == 1314:
                self.skipTest("This account cannot create symbolic links")
            raise
        with self.assertRaises(OSError):
            self.win.read_bytes(link, 20)
