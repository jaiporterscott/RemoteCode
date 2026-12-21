"""recover.py: each conversation is resumed with the agent it ran on (python3 -m unittest discover tests)."""
import json, os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import recover  # noqa: E402

AGENTS = {
    "claude": {"key": "claude", "cmd": "claude", "provider": "claude"},
    "claude-glimmer": {"key": "claude-glimmer", "cmd": "/home/admin/.local/bin/claude-glimmer", "provider": "claude"},
}


def _transcript(d, sid, cwd, models):
    lines = [{"type": "user", "cwd": cwd, "message": {"content": "hello"}}]
    for m in models:
        lines.append({"type": "assistant", "cwd": cwd, "message": {"model": m, "content": []}})
    p = os.path.join(d, sid + ".jsonl")
    with open(p, "w") as f:
        f.write("\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n")
    return p


class ModelTests(unittest.TestCase):
    def test_model_last_real_wins(self):
        with tempfile.TemporaryDirectory() as d:
            p = _transcript(d, "s", "/w", ["claude-opus-5-5", "muse-glimmer-1.5", "<synthetic>"])
            self.assertEqual(recover._model(p), "muse-glimmer-1.5")

    def test_model_none_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(recover._model(_transcript(d, "s", "/w", [])), "")
            self.assertEqual(recover._model(os.path.join(d, "nope.jsonl")), "")

    def test_agent_key_for_model(self):
        self.assertEqual(recover.agent_key_for_model("muse-glimmer-1.5"), "claude-glimmer")
        self.assertEqual(recover.agent_key_for_model("claude-opus-5-5"), "claude")
        self.assertEqual(recover.agent_key_for_model(""), "claude")


class RecoverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = tempfile.TemporaryDirectory()
        proj = os.path.join(self.tmp.name, "-w")
        os.makedirs(proj)
        _transcript(proj, "aaaaaaaa-0000-0000-0000-000000000001", self.work.name, ["claude-opus-5-5"])
        _transcript(proj, "aaaaaaaa-0000-0000-0000-000000000002", self.work.name, ["muse-glimmer-1.5"])
        self.launched = []
        patches = [
            mock.patch.object(recover, "PROJECTS_DIR", self.tmp.name),
            mock.patch.object(recover.config, "agent_by_key", side_effect=lambda k: AGENTS.get(k)),
            mock.patch.object(recover.config, "load_pane_names", return_value={}),
            mock.patch.object(recover.config, "claude_launch_cmd",
                              side_effect=lambda a, n, c, e: f"{a['cmd']} {e}"),
            mock.patch.object(recover.cd, "live_sessions", return_value={}),
            mock.patch.object(recover, "_existing_tmux_sessions", return_value=set()),
            mock.patch.object(recover, "_panes_by_session", return_value={}),
            mock.patch.object(recover.subprocess, "run", side_effect=self._run),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()
        self.work.cleanup()

    def _run(self, argv, **kw):
        self.launched.append(argv[-1])
        return mock.Mock(returncode=0, stderr="")

    def _by_sid(self, res):
        return {r["session_id"][-1]: r for r in res}

    def test_glimmer_session_resumes_on_glimmer_agent(self):
        with mock.patch.object(recover, "_glimmer_up", return_value=True):
            res = self._by_sid(recover.recover(projects={"w": self.work.name}))
        self.assertEqual(res["1"]["agent"], "claude")
        self.assertEqual(res["2"]["agent"], "claude-glimmer")
        self.assertEqual(res["2"]["action"], "restored")
        glimmer = [c for c in self.launched if "000000000002" in c]
        self.assertTrue(glimmer and glimmer[0].startswith("exec /home/admin/.local/bin/claude-glimmer --resume"))
        opus = [c for c in self.launched if "000000000001" in c]
        self.assertTrue(opus and opus[0].startswith("exec claude --resume"))

    def test_glimmer_down_left_dormant_never_on_anthropic(self):
        with mock.patch.object(recover, "_glimmer_up", return_value=False):
            res = self._by_sid(recover.recover(projects={"w": self.work.name}))
        self.assertEqual(res["2"]["action"], "skipped-backend-down")
        self.assertFalse([c for c in self.launched if "000000000002" in c])
        self.assertEqual(res["1"]["action"], "restored")

    def test_glimmer_agent_not_configured_is_an_error(self):
        with mock.patch.object(recover.config, "agent_by_key", side_effect=lambda k: AGENTS["claude"] if k == "claude" else None):
            res = self._by_sid(recover.recover(projects={"w": self.work.name}))
        self.assertEqual(res["2"]["action"], "error")
        self.assertIn("claude-glimmer", res["2"]["error"])
        self.assertFalse([c for c in self.launched if "000000000002" in c])


if __name__ == "__main__":
    unittest.main()
