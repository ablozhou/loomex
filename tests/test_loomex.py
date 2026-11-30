import asyncio
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loomex import LocalContext, LoomexError, Project, Runtime
from loomex.models import ChatModel
from loomex.testing import ReplayModel, mock_flow


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "review"


def response(agent, step, result):
    return {"agent": agent, "step": step, "result": result}


class TestReview(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.project = Project(EXAMPLE)
        config = json.loads((EXAMPLE / "host.json").read_text())
        self.users = config["users"]
        self.grants = config["grants"]

    def runtime(self, replies, **options):
        return mock_flow(self.project, replies, grants=self.grants,
                         context=LocalContext(self.users), **options)

    async def test_direct_call(self):
        rt = self.runtime([response("change-review", "review", "ok")])
        self.assertEqual("ok", await rt.run("review", {"kind": "planned", "request": "upgrade"}))
        self.assertEqual(["change-review"], [r["agent"] for r in rt.model.requests])

    async def test_route_and_return(self):
        rt = self.runtime([response("review", "choose", {"agent": "incident-review"}),
                           response("incident-review", "review", {"finding": "timing"})])
        result = await rt.run("review", {"request": "timeouts after upgrade"})
        self.assertEqual({"finding": "timing"}, result)
        self.assertIn("already happened", rt.model.requests[0]["candidates"]["incident-review"])
        rt.model.assert_complete()

    async def test_ambiguity_stops_at_parent(self):
        rt = self.runtime([response("review", "choose", {"question": "Before or after rollout?"})])
        self.assertIn("question", await rt.run("review", {"request": "review"}))
        self.assertEqual(1, len(rt.model.requests))

    async def test_denied_candidate_and_direct_call(self):
        self.grants["review"]["children"] = ["incident-review"]
        rt = self.runtime([response("review", "choose", {"agent": "change-review"})])
        with self.assertRaises(LoomexError) as caught:
            await rt.run("review", {"request": "guess"})
        self.assertEqual("invalid_output", caught.exception.code)
        self.assertNotIn("change-review", rt.model.requests[0]["candidates"])
        with self.assertRaises(LoomexError) as caught:
            await rt.run("review", {"kind": "planned", "request": "upgrade"})
        self.assertEqual("permission_denied", caught.exception.code)

    async def test_scope_switch_in_same_session(self):
        user = self.users["local"]
        user["active"], user["grants"] = "A", ["A"]
        for kind in ("message", "summary", "retrieval", "tool_result"):
            user["items"].append(dict(slot="work_context", scopes=["A"], revision=kind, text="A-only-" + kind))
        user["items"].extend([dict(slot="work_context", scopes=["A", "B"], revision="mixed", text="mixed-history"),
                              dict(slot="work_context", revision="old", text="untagged-history")])
        rt = self.runtime([response("change-review", "review", "A"), response("change-review", "review", "B")])
        task = {"kind": "planned", "request": "weekly change"}
        await rt.run("review", task, session="same-chat")
        self.assertIn("A-only-tool_result", json.dumps(rt.model.requests[0]))
        user["active"], user["grants"] = None, []
        with self.assertRaises(LoomexError) as caught:
            await rt.run("review", task, session="same-chat")
        self.assertEqual("context_required", caught.exception.code)
        user["active"], user["grants"] = "B", ["B"]
        await rt.run("review", task, session="same-chat")
        actual = json.dumps(rt.model.requests[-1])
        self.assertIn("Vancouver", actual)
        self.assertIn("concise", actual)
        for forbidden in ("legacy", "A-only", "mixed-history", "untagged-history"):
            self.assertNotIn(forbidden, actual)

    async def test_budget(self):
        rt = self.runtime([response("review", "choose", {"agent": "incident-review"})], max_host_calls=1)
        with self.assertRaises(LoomexError) as caught:
            await rt.run("review", {"request": "failure"})
        self.assertEqual("budget_exceeded", caught.exception.code)

    async def test_revoke_between_model_and_child(self):
        async def revoke(request):
            self.users["local"]["grants"] = []
            return {"agent": "incident-review"}

        rt = Runtime(self.project, revoke, grants=self.grants, context=LocalContext(self.users))
        with self.assertRaises(LoomexError) as caught:
            await rt.run("review", {"request": "failure"})
        self.assertEqual("permission_denied", caught.exception.code)


class TestContracts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def manifest(self, name="leaf", **data):
        self.write(name + ".meta.json", json.dumps({"agent": {"id": name}, **data}))

    async def test_formats_and_readonly_params(self):
        self.write("leaf.py", "from loomex import meta\nasync def run(inputs):\n p = meta.params\n p['n'] = 99\n return meta.params['n']\n")
        configs = {"toml": '[agent]\nid="leaf"\n[params]\nn=1',
                   "yaml": "agent:\n  id: leaf\nparams:\n  n: 1",
                   "json": '{"agent":{"id":"leaf"},"params":{"n":1}}'}
        revisions = set()
        for fmt, body in configs.items():
            name = "leaf.meta." + fmt
            self.write(name, body)
            rt = mock_flow(self.root, [])
            revisions.add(rt.project.agents["leaf"].revision)
            self.assertEqual(1, await rt.run("leaf", {}))
            (self.root / name).unlink()
        self.assertEqual(1, len(revisions))

    def test_duplicate_meta_or_flow(self):
        self.manifest()
        self.write("leaf.py", "async def run(inputs): return inputs")
        self.write("copy/leaf.py", "async def run(inputs): return inputs")
        with self.assertRaisesRegex(LoomexError, "Ambiguous"):
            Project(self.root)
        (self.root / "copy/leaf.py").unlink()
        self.write("leaf.meta.toml", '[agent]\nid="leaf"')
        with self.assertRaisesRegex(LoomexError, "Duplicate"):
            Project(self.root)

    def test_static_check_does_not_execute_flow(self):
        self.manifest()
        self.write("leaf.py", "raise RuntimeError('executed')\nasync def run(inputs): return await ask('typo', {})")
        with self.assertRaisesRegex(LoomexError, "typo"):
            Project(self.root)

    async def test_schema_and_dollar_escape(self):
        self.manifest(schemas={"input": {"required": ["name"]}, "output": {"type": "number"}})
        self.write("leaf.agent.md", "Shared\n## greet\nHello $name $$5 $STEP_NAME")
        rt = mock_flow(self.root, [response("leaf", "greet", "wrong type")])
        with self.assertRaisesRegex(LoomexError, "required property"):
            await rt.run("leaf", {})
        with self.assertRaises(LoomexError) as caught:
            await rt.run("leaf", {"name": "Ada"})
        self.assertEqual("invalid_output", caught.exception.code)
        self.assertIn("Hello Ada $5 greet", rt.model.requests[0]["prompt"])

    async def test_tool_approval_and_parallel_isolation(self):
        self.manifest(security={"allowed_mcp_tools": ["local/echo"]})
        self.write("leaf.py", "from loomex import approve, tool\nasync def run(inputs):\n"
                   " if await approve(inputs): return await tool('local/echo', inputs)\n return None")
        async def echo(params):
            await asyncio.sleep(0)
            return params["value"]

        async def yes(payload):
            return True

        rt = Runtime(self.root, ReplayModel([]), grants={"leaf": {"tools": ["local/echo"]}},
                     approval=yes, tools={"local/echo": echo})
        results = await asyncio.gather(*(rt.run("leaf", {"value": n}) for n in range(4)))
        self.assertEqual(list(range(4)), results)

    def test_explicit_file_outside_prompt_root(self):
        self.write("loomex.toml", '[paths]\nprompts=["published"]')
        self.write("published/ok.agent.md", "## greet\nHi")
        self.write("drafts/private.agent.md", "## greet\nHi")
        self.manifest(bindings={"steps": {"greet": "drafts/private.agent.md#greet"}})
        with self.assertRaisesRegex(LoomexError, "outside"):
            Project(self.root)

    async def test_shared_steps_separate_bindings(self):
        self.write("shared.py", "from loomex import ask\nasync def run(inputs): return await ask('x', inputs)")
        self.write("p.agent.md", "## one\nOne\n## two\nTwo")
        for name, step in [("a", "one"), ("b", "two")]:
            self.manifest(name, bindings={"flow": "shared.py", "steps": {"x": "p.agent.md#" + step}})
        rt = mock_flow(self.root, [response("a", "x", 1), response("b", "x", 2)])
        for name in ("a", "b"):
            await rt.run(name, {})
        self.assertEqual(["One", "Two"], [r["prompt"] for r in rt.model.requests])

    async def test_age_and_policy_revision(self):
        self.manifest(params={"min_age": 25})
        self.write("leaf.py", "from datetime import date\nfrom loomex import meta\nasync def run(inputs):\n"
                   " birth = date.fromisoformat(inputs['birth'])\n today = date.fromisoformat(inputs['as_of'])\n"
                   " age = today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))\n"
                   " return age >= meta.params['min_age']")
        rt = mock_flow(self.root, [])
        task = {"birth": "2000-06-15", "as_of": "2023-06-15"}
        self.assertFalse(await rt.run("leaf", task))
        self.assertFalse(await rt.run("leaf", dict(task, as_of="2025-06-14")))
        self.assertTrue(await rt.run("leaf", dict(task, as_of="2025-06-15")))
        self.manifest(params={"min_age": 21})
        updated = mock_flow(self.root, [])
        self.assertTrue(await updated.run("leaf", task))
        self.assertFalse(await rt.run("leaf", task))
        self.assertNotEqual(rt.project.agents["leaf"].revision, updated.project.agents["leaf"].revision)

    async def test_recursive_call_cannot_escape_depth_limit(self):
        self.manifest(security={"allowed_sub_agents": ["leaf"]})
        self.write("leaf.py", "from loomex import call\nasync def run(inputs): return await call('leaf', inputs)")
        rt = mock_flow(self.root, [], grants={"leaf": {"children": ["leaf"]}}, max_call_depth=1)
        with self.assertRaises(LoomexError) as caught:
            await rt.run("leaf", {})
        self.assertEqual("budget_exceeded", caught.exception.code)

    def test_lint_checks_keyword_args_and_set_candidates(self):
        self.manifest()
        self.write("leaf.agent.md", "## greet\nHello $name")
        self.write("leaf.py", "from loomex import ask\nasync def run(inputs):\n"
                   " return await ask(step='greet', variables={})\n")
        with self.assertRaisesRegex(LoomexError, "missing variables"):
            Project(self.root)
        self.write("leaf.py", "from loomex import ask\nasync def run(inputs):\n"
                   " return await ask('greet', {'name': 'Ada'}, candidates={'unknown'})\n")
        with self.assertRaisesRegex(LoomexError, "undeclared candidate"):
            Project(self.root)

    async def test_entry_step_and_empty_step_alias(self):
        self.write("leaf.agent.md", "## one\nFirst\n## two\nSecond")
        self.manifest(bindings={"entry_step": "two"})
        rt = mock_flow(self.root, [response("leaf", "two", "ok")])
        self.assertEqual("ok", await rt.run("leaf", {}))
        self.manifest(bindings={"steps": {"": "leaf.agent.md#one"}})
        with self.assertRaisesRegex(LoomexError, "Step name must be nonempty"):
            Project(self.root)

    async def test_malformed_context_tags_and_nonstring_targets(self):
        self.manifest()
        self.write("leaf.py", "from loomex import call\nasync def run(inputs): return await call(['bad'], {})")
        users = {"local": {"active": "A", "grants": ["A"], "items": [
            {"slot": "work_context", "scopes": [{"bad": 1}], "revision": "r1", "text": "skip"},
            {"slot": "work_context", "scopes": ["A"], "revision": "r2", "text": "ok"},
        ]}}
        ctx = LocalContext(users)
        resolved = ctx.resolve("local", "A", {"work_context"}, "2026-01-01")
        self.assertEqual(["r2"], [i["revision"] for i in resolved["work_context"]])
        rt = mock_flow(self.root, [])
        with self.assertRaises(LoomexError) as caught:
            await rt.run("leaf", {})
        self.assertEqual("permission_denied", caught.exception.code)


class TestCLI(unittest.TestCase):
    def command(self, *args):
        return subprocess.run([sys.executable, "-m", "loomex", *map(str, args)],
                              cwd=EXAMPLE.parents[1], capture_output=True, text=True, timeout=35)

    def test_check_run_and_diagnostics(self):
        checked = self.command("check", "--project", EXAMPLE)
        self.assertEqual(0, checked.returncode, checked.stderr)
        self.assertEqual(3, len(json.loads(checked.stdout)["agents"]))
        result = self.command("run", "review", "--project", EXAMPLE, "--host", EXAMPLE / "host.json",
                              "--input-file", EXAMPLE / "request.json", "--replay", EXAMPLE / "replies.json",
                              "--trace", "--timeout", "25")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("Vancouver", json.loads(result.stdout))
        self.assertTrue(any(json.loads(line)["event"] == "call" for line in result.stderr.splitlines()))
        error = self.command("run", "missing", "--project", EXAMPLE)
        self.assertNotEqual(0, error.returncode)
        self.assertEqual("unknown_agent", json.loads(error.stderr)["error"])

    def test_cli_terminates_cpu_bound_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "cpu.meta.toml").write_text('[agent]\nid="cpu"\n')
            (root / "cpu.py").write_text(
                "from pathlib import Path\nasync def run(inputs):\n"
                " Path(inputs['marker']).touch()\n while True:\n  pass\n")
            marker = root / "started"
            result = self.command("run", "cpu", "--project", root, "--timeout", "6",
                                  "--input", json.dumps({"marker": str(marker)}))
            self.assertTrue(marker.is_file(), result.stderr)
            self.assertNotEqual(0, result.returncode)
            self.assertEqual("timeout", json.loads(result.stderr)["error"])


class TestChatModel(unittest.IsolatedAsyncioTestCase):
    async def test_model_response_and_sent_context(self):
        config = {"LOOMEX_MODEL_URL": "https://model.example/chat/completions", "LOOMEX_MODEL": "test-model"}
        reply = {"choices": [{"message": {"content": '{"answer": "ok"}'}}]}
        with patch.dict("os.environ", config, clear=True), patch("loomex.models.urlopen") as send:
            send.return_value = io.BytesIO(json.dumps(reply).encode())
            payload = {"prompt": "Test", "context": {"work_context": ["current"]}}
            self.assertEqual({"answer": "ok"}, await ChatModel()(payload))
            body = json.loads(send.call_args.args[0].data)
            self.assertEqual("test-model", body["model"])
            self.assertEqual(payload, json.loads(body["messages"][1]["content"]))

    async def test_missing_configuration(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(LoomexError) as caught:
            await ChatModel()({})
        self.assertEqual("model_unavailable", caught.exception.code)
