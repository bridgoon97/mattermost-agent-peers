import os
import unittest
from unittest.mock import patch

import owner_files as files
import test_unified as base


class OwnerFilesTests(unittest.TestCase):
    setUp = base.UnifiedTests.setUp
    open = base.UnifiedTests.open

    def fixture(self):
        self.root = self.folder/"my docs"
        self.root.mkdir()
        self.note = self.root/"unit.txt"
        self.note.write_text("SYNTH421")
        self.request = f'请帮我读取 "{self.note}" 总结'
        return self.open(read_roots=[str(self.root)])

    def test_owner_once_no_recall(self):
        bot = self.fixture()
        post = self.mm.send(self.request)
        bot.handle(post)
        bot.handle(post)
        self.assertEqual(len(self.backend.prompts), 1)
        self.assertIn("SYNTH421", self.backend.prompts[0])
        self.assertNotIn(str(self.root.name), self.backend.prompts[0])
        bot.db.close()
        bot.lock.close()
        bot = self.open(read_roots=[str(self.root)])
        bot.handle(post)
        bot.handle(self.mm.send("normal"))
        self.assertEqual(len(self.backend.prompts), 2)
        self.assertNotIn("SYNTH421", self.backend.prompts[-1])
        self.assertNotIn("unit.txt", self.backend.prompts[-1])

    def test_names_search_and_replay(self):
        bot = self.fixture()
        for name in ("tokens.txt", ".env.txt", "credentials.md", "api_key.txt", "bad.exe"):
            (self.root/name).write_text("SYNTH421")
        for q in (f'列出 "{self.root}"', f'搜索 "{self.root}" SYNTH'):
            post = self.mm.send(q)
            bot.handle(post)
            bot.handle(post)
            self.assertEqual(self.mm.replies[-1]["message"].splitlines()[1:], ["unit.txt"])
        self.assertEqual(len(self.mm.replies), 2)
        bot.handle(self.mm.send("读取文件"))
        self.assertIn("路径", self.mm.replies[-1]["message"])
        self.assertFalse(self.backend.prompts)

    def test_reject_bad_paths_and_files(self):
        bot = self.fixture()
        outside = self.folder/"outside.txt"
        outside.write_text("outside")
        os.link(outside, self.root/"hard.txt")
        for name, data in (("big.txt", b"x"*17000), ("binary.txt", b"\0"),
                           ("secret.md", b"abc"), ("sample.txt", b"Bearer abc")):
            (self.root/name).write_bytes(data)
        (self.folder/"escape.txt").write_text("NO_ACCESS")
        link = self.root/"redirect"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.folder), str(link))
        else:
            link.symlink_to(self.folder)
            os.mkfifo(self.root/"pipe.txt")
        for path in (outside, self.root/".."/"outside.txt", self.root/"hard.txt",
                     self.root/"big.txt", self.root/"binary.txt", self.root/"secret.md",
                     self.root/"sample.txt", self.root/"pipe.txt", link/"escape.txt",
                     str(self.note)+":extra.txt", r"\\server\share\x.txt", r"\\?\C:\x.txt"):
            bot.handle(self.mm.send(f'read "{path}"'))
        self.assertFalse(self.backend.prompts)

    def test_only_live_owner_and_recheck(self):
        bot = self.fixture()
        for overrides in [dict(user_id=base.OUTSIDE), dict(file_ids=[base.A]),
                          dict(props={"from_webhook": True}), dict(create_at=1),
                          dict(edit_at=1), dict(root_id=base.B)]:
            bot.handle(self.mm.send(self.request, **overrides))
        self.assertFalse(self.backend.prompts)
        row = self.mm.send(self.request)
        query = bot.browser.query

        def changed(action):
            data = query(action)
            row["edit_at"] = 3
            return data
        with patch.object(bot.browser, "query", changed), self.assertRaises(ValueError):
            bot.handle(row.copy())
        self.assertFalse(self.backend.prompts)
        with patch.object(self.backend, "ask", side_effect=self.revoke), self.assertRaises(ValueError):
            bot.handle(self.mm.send(self.request))
        self.assertFalse(self.mm.replies)

    def revoke(self, prompt):
        self.mm.members.clear()
        return '{"answer":"blocked"}'

    def test_disabled_and_nonowner(self):
        with self.assertRaises(ValueError):
            self.open("human", read_roots=[str(self.folder)])
        bot = self.open()
        self.assertIsNone(bot.browser)

    def test_no_peer_or_team_roots(self):
        from unified import routes
        cfg = dict(mattermost_url="http://127.0.0.1", mattermost_token_env="TEST",
                   bot_name="alpha", state_dir=str(self.folder),
                   owner=dict(user_id=base.HUMAN, channel_id=base.DM))
        blocked = dict(channel_id=base.CHANNEL, read_roots=[str(self.folder)])
        for kind in ("human", "bot"):
            with self.assertRaises(ValueError):
                routes(dict(cfg, direct=[dict(blocked, kind=kind, user_id=base.B)]))
        with self.assertRaises(ValueError):
            routes(dict(cfg, project=blocked))

    def test_model_path_is_inert(self):
        bot = self.fixture()
        result = '{"answer":"ok","read":"/other.txt","request_source":"private"}'
        with patch.object(self.backend, "ask", return_value=result), patch.object(
                bot.browser, "query", wraps=bot.browser.query) as query:
            bot.handle(self.mm.send(self.request))
            self.assertEqual(query.call_count, 1)
        self.assertEqual(self.mm.replies[-1]["message"], "ok")
        self.assertEqual(bot.db.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 0)

    def test_root_swap(self):
        bot = self.fixture()
        self.root.rename(self.folder/"old")
        self.root.mkdir()
        self.note.write_text("replacement")
        bot.handle(self.mm.send(self.request))
        self.assertFalse(self.backend.prompts)
