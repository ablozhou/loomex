import asyncio
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loomex import (
    HTTPEmbeddingProvider,
    LlamaIndexRetrievalProvider,
    LocalContext,
    LoomexError,
    Project,
    Loom,
    SQLiteRetrievalProvider,
    ScriptEmbeddingProvider,
    ingest_directory,
    semantic_chunk,
)
from loomex.models import ChatModel
from loomex.testing import ReplayModel, mock_flow


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "doc_review"


def response(agent, step, result):
    return {"agent": agent, "step": step, "result": result}


class TestReview(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "loomex.toml").write_text('[paths]\nmeta = ["meta"]\nflows = ["flows"]\nagents = ["agents"]\n')
        (root / "meta").mkdir()
        (root / "flows").mkdir()
        (root / "agents").mkdir()
        (root / "meta" / "review.meta.toml").write_text(
            '[agent]\nid = "review"\ndescription = "Coordinate."\n'
            '[bindings]\nflow = "flows/review.py"\n[bindings.steps]\nchoose = "agents/review.agent.md#choose"\n'
            '[security]\nallowed_sub_agents = ["change-review", "incident-review"]\n'
            '[input.vars]\nrequest = { type = "string", minLength = 1, required = true }\n'
        )
        (root / "meta" / "change-review.meta.yaml").write_text(
            'agent:\n  id: change-review\n  description: Assess a proposed change.\n'
            'bindings:\n  steps:\n    review: agents/review.agent.md#change\n'
            'context:\n  required: [work_context]\n  optional: [personal_preferences]\n'
        )
        (root / "meta" / "incident-review.meta.json").write_text(json.dumps({
            "agent": {"id": "incident-review", "description": "Investigate a failure that has already happened."},
            "bindings": {"steps": {"review": "agents/review.agent.md#incident"}},
            "context": {"required": ["work_context"], "optional": ["personal_preferences"]},
        }))
        (root / "flows" / "review.py").write_text(
            'async def run(flow, inputs):\n'
            '    task = {"request": inputs["request"]}\n'
            '    if inputs.get("kind") == "planned":\n'
            '        return await flow.call("change-review", task)\n'
            '    route = await flow.ask("choose", task, candidates=["change-review", "incident-review"])\n'
            '    if "question" in route:\n'
            '        return route\n'
            '    return await flow.call(route["agent"], task)\n'
        )
        (root / "agents" / "review.agent.md").write_text(
            '## choose\nSelect for $request\n## change\nChange $request\n## incident\nIncident $request\n'
        )
        self.project = Project(root)
        self.users = {
            "local": {
                "active": "B",
                "grants": ["B"],
                "items": [
                    {"slot": "work_context", "scopes": ["A"], "revision": "a1", "text": "A uses a legacy report template."},
                    {"slot": "work_context", "scopes": ["B"], "revision": "b1", "text": "B stages changes in Vancouver."},
                    {"slot": "personal_preferences", "scopes": ["personal"], "revision": "p1", "text": "Keep reports concise."},
                ],
            }
        }
        self.security = {"default_policy": "allow", "agents": {"review": {"allow": {"children": ["change-review", "incident-review"]}}}}

    def test_agent_skills_directory_adapter(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "meta").mkdir()
        skill_dir = root / "agents" / "brief"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: brief\n"
            "description: Summarize text briefly. Use for concise text transformations.\n"
            "metadata:\n"
            "  author: loomex\n"
            "  version: \"1.2\"\n"
            "allowed-tools: Read\n"
            "---\n\n"
            "Summarize $text in a concise format.\n",
            encoding="utf-8",
        )
        (skill_dir / "loomex.toml").write_text(
            "[params]\nmode = \"brief\"\n"
            "[context]\nrequired = []\noptional = []\n"
            "[input.vars]\ntext = { type = \"string\", required = true }\n"
            "[security]\nallowed_mcp_tools = []\n",
            encoding="utf-8",
        )
        (root / "loomex.toml").write_text(
            '[paths]\nmeta = ["meta"]\nflows = ["flows"]\nagents = ["agents"]\n',
            encoding="utf-8",
        )
        (root / "flows").mkdir()
        (root / "meta" / "brief.meta.toml").write_text(
            "[agent]\n"
            'id = "brief"\n'
            'version = "2.0"\n'
            'description = "Security-controlled brief skill."\n'
            'role = "text-transformer"\n'
            'capability_tags = ["text", "summary"]\n'
            "[security]\n"
            'allowed_mcp_tools = ["mcp://approved/read"]\n',
            encoding="utf-8",
        )

        project = Project(root)
        agent = project.agents["brief"]
        self.assertEqual("brief", agent.id)
        self.assertEqual("2.0", agent.version)
        self.assertEqual("Security-controlled brief skill.", agent.description)
        self.assertEqual("text-transformer", agent.role)
        self.assertEqual(("text", "summary"), agent.capability_tags)
        self.assertEqual("agent-skills", agent.source)
        self.assertEqual("instructions", agent.entry)
        self.assertEqual(("mcp://approved/read",), agent.tools)

    def test_root_agent_skill_adapter(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "meta").mkdir()
        (root / "agents").mkdir()
        (root / "agents" / "SKILL.md").write_text(
            "---\n"
            "name: main-agent\n"
            "description: The root main Agent Skill.\n"
            "metadata:\n"
            "  version: \"1.0\"\n"
            "---\n\n"
            "Execute the main Agent instructions.\n",
            encoding="utf-8",
        )
        (root / "loomex.toml").write_text(
            '[paths]\nmeta = ["meta"]\nflows = ["flows"]\nagents = ["agents"]\n',
            encoding="utf-8",
        )
        (root / "flows").mkdir()

        project = Project(root)
        agent = project.agents["main-agent"]
        self.assertEqual("main-agent", agent.id)
        self.assertEqual("instructions", agent.entry)

    def runtime(self, replies, **options):
        return mock_flow(self.project, replies, security=self.security,
                         context=LocalContext(self.users), **options)

    async def test_direct_call(self):
        loom = self.runtime([response("change-review", "review", "ok")])
        self.assertEqual("ok", await loom.run("review", {"kind": "planned", "request": "upgrade"}))
        self.assertEqual(["change-review"], [r["agent"] for r in loom.model.requests])

    async def test_optional_depox_registration_and_unregistration(self):
        class FakeDepox:
            def __init__(self):
                self.registered = []
                self.unregistered = []

            async def register(self, agent):
                self.registered.append(agent.id)

            async def unregister(self, agent):
                self.unregistered.append(agent.id)

        depox = FakeDepox()
        loom = self.runtime([response("change-review", "review", "ok")], depox=depox)
        await loom.register_agents()
        await loom.register_agents()
        await loom.run("review", {"kind": "planned", "request": "upgrade"})
        self.assertEqual(sorted(self.project.agents), depox.registered)
        await loom.aclose()
        self.assertEqual(sorted(self.project.agents), depox.unregistered)

    async def test_optional_plugin_lifecycle(self):
        class FakePlugin:
            def __init__(self):
                self.started = False
                self.events = []
                self.completed = []
                self.stopped = False

            def on_start(self):
                self.started = True

            def on_event(self, event):
                self.events.append(event["event"])

            async def on_run_complete(self, summary):
                self.completed.append(summary["status"])

            def on_shutdown(self):
                self.stopped = True

        plugin = FakePlugin()
        loom = self.runtime([response("change-review", "review", "ok")], plugins=[plugin])
        await loom.run("review", {"kind": "planned", "request": "upgrade"})
        await loom.aclose()
        self.assertTrue(plugin.started)
        self.assertIn("run_start", plugin.events)
        self.assertIn("enter", plugin.events)
        self.assertIn("return", plugin.events)
        self.assertEqual(["ok"], plugin.completed)
        self.assertTrue(plugin.stopped)

    async def test_route_and_return(self):
        loom = self.runtime([response("review", "choose", {"agent": "incident-review"}),
                           response("incident-review", "review", {"finding": "timing"})])
        result = await loom.run("review", {"request": "timeouts after upgrade"})
        self.assertEqual({"finding": "timing"}, result)
        self.assertIn("already happened", loom.model.requests[0]["candidates"]["incident-review"])
        loom.model.assert_complete()

    async def test_ambiguity_stops_at_parent(self):
        loom = self.runtime([response("review", "choose", {"question": "Before or after rollout?"})])
        self.assertIn("question", await loom.run("review", {"request": "review"}))
        self.assertEqual(1, len(loom.model.requests))

    async def test_denied_candidate_and_direct_call(self):
        self.security["agents"]["review"]["allow"]["children"] = ["incident-review"]
        loom = self.runtime([response("review", "choose", {"agent": "change-review"})])
        with self.assertRaises(LoomexError) as caught:
            await loom.run("review", {"request": "guess"})
        self.assertEqual("invalid_output", caught.exception.code)
        self.assertNotIn("change-review", loom.model.requests[0]["candidates"])
        with self.assertRaises(LoomexError) as caught:
            await loom.run("review", {"kind": "planned", "request": "upgrade"})
        self.assertEqual("permission_denied", caught.exception.code)

    async def test_scope_switch_in_same_session(self):
        user = self.users["local"]
        user["active"], user["grants"] = "A", ["A"]
        for kind in ("message", "summary", "retrieval", "tool_result"):
            user["items"].append(dict(slot="work_context", scopes=["A"], revision=kind, text="A-only-" + kind))
        user["items"].extend([dict(slot="work_context", scopes=["A", "B"], revision="mixed", text="mixed-history"),
                              dict(slot="work_context", revision="old", text="untagged-history")])
        loom = self.runtime([response("change-review", "review", "A"), response("change-review", "review", "B")])
        task = {"kind": "planned", "request": "weekly change"}
        await loom.run("review", task, session="same-chat")
        self.assertIn("A-only-tool_result", json.dumps(loom.model.requests[0]))
        user["active"], user["grants"] = None, []
        with self.assertRaises(LoomexError) as caught:
            await loom.run("review", task, session="same-chat")
        self.assertEqual("context_required", caught.exception.code)
        user["active"], user["grants"] = "B", ["B"]
        await loom.run("review", task, session="same-chat")
        actual = json.dumps(loom.model.requests[-1])
        self.assertIn("Vancouver", actual)
        self.assertIn("concise", actual)
        for forbidden in ("legacy", "A-only", "mixed-history", "untagged-history"):
            self.assertNotIn(forbidden, actual)

    async def test_budget(self):
        loom = self.runtime([response("review", "choose", {"agent": "incident-review"})], max_calls=1)
        with self.assertRaises(LoomexError) as caught:
            await loom.run("review", {"request": "failure"})
        self.assertEqual("budget_exceeded", caught.exception.code)

    async def test_revoke_between_model_and_child(self):
        async def revoke(request):
            self.users["local"]["grants"] = []
            return {"agent": "incident-review"}

        loom = Loom(self.project, revoke, security=self.security, context=LocalContext(self.users))
        with self.assertRaises(LoomexError) as caught:
            await loom.run("review", {"request": "failure"})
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
        self.write("leaf.py", "async def run(flow, inputs):\n p = flow.params\n p['n'] = 99\n return flow.params['n']\n")
        configs = {"toml": '[agent]\nid="leaf"\n[params]\nn=1',
                   "yaml": "agent:\n  id: leaf\nparams:\n  n: 1",
                   "json": '{"agent":{"id":"leaf"},"params":{"n":1}}'}
        revisions = set()
        for fmt, body in configs.items():
            name = "leaf.meta." + fmt
            self.write(name, body)
            loom = mock_flow(self.root, [])
            revisions.add(loom.project.agents["leaf"].revision)
            self.assertEqual(1, await loom.run("leaf", {}))
            (self.root / name).unlink()
        self.assertEqual(1, len(revisions))

    def test_duplicate_meta_or_flow(self):
        self.manifest()
        self.write("leaf.py", "async def run(flow, inputs): return inputs")
        self.write("copy/leaf.py", "async def run(flow, inputs): return inputs")
        with self.assertRaisesRegex(LoomexError, "Ambiguous"):
            Project(self.root)
        (self.root / "copy/leaf.py").unlink()
        self.write("leaf.meta.toml", '[agent]\nid="leaf"')
        with self.assertRaisesRegex(LoomexError, "Duplicate"):
            Project(self.root)

    def test_static_check_does_not_execute_flow(self):
        self.manifest()
        self.write("leaf.py", "raise RuntimeError('executed')\nasync def run(flow, inputs): return await flow.ask('typo', {})")
        with self.assertRaisesRegex(LoomexError, "typo"):
            Project(self.root)

    async def test_schema_and_dollar_escape(self):
        self.manifest(schemas={"input": {"required": ["name"]}, "output": {"type": "number"}})
        self.write("leaf.agent.md", "Shared\n## greet\nHello $name $$5 $STEP_NAME")
        loom = mock_flow(self.root, [response("leaf", "greet", "wrong type")])
        with self.assertRaisesRegex(LoomexError, "required property"):
            await loom.run("leaf", {})
        with self.assertRaises(LoomexError) as caught:
            await loom.run("leaf", {"name": "Ada"})
        self.assertEqual("invalid_output", caught.exception.code)
        self.assertIn("Hello Ada $5 greet", loom.model.requests[0]["prompt"])

    async def test_tool_approval_and_parallel_isolation(self):
        self.manifest(security={"allowed_mcp_tools": ["local/echo"]})
        self.write("leaf.py", "async def run(flow, inputs):\n"
                   " if await flow.approve(inputs): return await flow.tool('local/echo', inputs)\n return None")
        async def echo(params):
            await asyncio.sleep(0)
            return params["value"]

        async def yes(payload):
            return True

        loom = Loom(self.root, ReplayModel([]), security={"agents": {"leaf": {"allow": {"tools": ["local/echo"]}}}},
                     approval=yes, tools={"local/echo": echo})
        results = await asyncio.gather(*(loom.run("leaf", {"value": n}) for n in range(4)))
        self.assertEqual(list(range(4)), results)

    def test_explicit_file_outside_prompt_root(self):
        self.write("loomex.toml", '[paths]\nagents=["published"]')
        self.write("published/ok.agent.md", "## greet\nHi")
        self.write("drafts/private.agent.md", "## greet\nHi")
        self.manifest(bindings={"steps": {"greet": "drafts/private.agent.md#greet"}})
        with self.assertRaisesRegex(LoomexError, "outside"):
            Project(self.root)

    async def test_shared_steps_separate_bindings(self):
        self.write("shared.py", "async def run(flow, inputs): return await flow.ask('x', inputs)")
        self.write("p.agent.md", "## one\nOne\n## two\nTwo")
        for name, step in [("a", "one"), ("b", "two")]:
            self.manifest(name, bindings={"flow": "shared.py", "steps": {"x": "p.agent.md#" + step}})
        loom = mock_flow(self.root, [response("a", "x", 1), response("b", "x", 2)])
        for name in ("a", "b"):
            await loom.run(name, {})
        self.assertEqual(["One", "Two"], [r["prompt"] for r in loom.model.requests])

    async def test_age_and_policy_revision(self):
        self.manifest(params={"min_age": 25})
        self.write("leaf.py", "from datetime import date\nasync def run(flow, inputs):\n"
                   " birth = date.fromisoformat(inputs['birth'])\n today = date.fromisoformat(inputs['as_of'])\n"
                   " age = today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))\n"
                   " return age >= flow.params['min_age']")
        loom = mock_flow(self.root, [])
        task = {"birth": "2000-06-15", "as_of": "2023-06-15"}
        self.assertFalse(await loom.run("leaf", task))
        self.assertFalse(await loom.run("leaf", dict(task, as_of="2025-06-14")))
        self.assertTrue(await loom.run("leaf", dict(task, as_of="2025-06-15")))
        self.manifest(params={"min_age": 21})
        updated = mock_flow(self.root, [])
        self.assertTrue(await updated.run("leaf", task))
        self.assertFalse(await loom.run("leaf", task))
        self.assertNotEqual(loom.project.agents["leaf"].revision, updated.project.agents["leaf"].revision)

    async def test_recursive_call_cannot_escape_depth_limit(self):
        self.manifest(security={"allowed_sub_agents": ["leaf"]})
        self.write("leaf.py", "async def run(flow, inputs): return await flow.call('leaf', inputs)")
        loom = mock_flow(self.root, [], security={"agents": {"leaf": {"allow": {"children": ["leaf"]}}}}, max_call_depth=1)
        with self.assertRaises(LoomexError) as caught:
            await loom.run("leaf", {})
        self.assertEqual("budget_exceeded", caught.exception.code)

    def test_lint_checks_keyword_args_and_set_candidates(self):
        self.manifest()
        self.write("leaf.agent.md", "## greet\nHello $name")
        self.write("leaf.py", "async def run(flow, inputs):\n"
                   " return await flow.ask(step='greet', variables={})\n")
        proj = Project(self.root)
        self.assertTrue(any("missing variables" in w for w in proj.warnings))
        self.write("leaf.py", "async def run(flow, inputs):\n"
                   " return await flow.ask('greet', {'name': 'Ada'}, candidates={'unknown'})\n")
        with self.assertRaisesRegex(LoomexError, "undeclared candidate"):
            Project(self.root)

    async def test_entry_step_and_empty_step_alias(self):
        self.write("leaf.agent.md", "## one\nFirst\n## two\nSecond")
        self.manifest(bindings={"entry_step": "two"})
        loom = mock_flow(self.root, [response("leaf", "two", "ok")])
        self.assertEqual("ok", await loom.run("leaf", {}))
        self.manifest(bindings={"steps": {"": "leaf.agent.md#one"}})
        with self.assertRaisesRegex(LoomexError, "non-empty"):
            Project(self.root)

    async def test_malformed_context_tags_and_nonstring_targets(self):
        self.manifest()
        self.write("leaf.py", "async def run(flow, inputs): return await flow.call(['bad'], {})")
        users = {"local": {"active": "A", "grants": ["A"], "items": [
            {"slot": "work_context", "scopes": [{"bad": 1}], "revision": "r1", "text": "skip"},
            {"slot": "work_context", "scopes": ["A"], "revision": "r2", "text": "ok"},
        ]}}
        ctx = LocalContext(users)
        resolved = ctx.resolve("local", "A", {"work_context"}, "2026-01-01")
        self.assertEqual(["r2"], [i["revision"] for i in resolved["work_context"]])
        loom = mock_flow(self.root, [])
        with self.assertRaises(LoomexError) as caught:
            await loom.run("leaf", {})
        self.assertEqual("permission_denied", caught.exception.code)

    async def test_from_config_toml_and_direct_flow_unit_test(self):
        self.write("system.toml", 'max_calls = 5\nactive_models = ["default"]\n'
                   '[models.default]\nurl = "https://m.example/v1"\nmodel = "gpt-test"\n')
        loom = Loom.from_config(EXAMPLE, self.root / "system.toml")
        self.assertEqual(5, loom.max_calls)
        self.assertEqual("https://m.example/v1", loom.model.url)
        self.assertEqual("gpt-test", loom.model.model)

        class FakeFlow:
            params = {"max_rounds": 2}

            async def call(self, agent_id, inputs):
                if agent_id == "critic":
                    return {"passed": True, "feedback": "ok"}
                return {"text": inputs["text"]}

        ns = {}
        exec((EXAMPLE / "flows" / "doc_review.py").read_text(encoding="utf-8"), ns)
        direct = await ns["run"](FakeFlow(), {"text": "hello"})
        self.assertEqual({"passed": True, "rounds": 1, "text": "hello", "history": [{"round": 1, "passed": True, "feedback": "ok"}]}, direct)

    async def test_meta_and_agents_skills_paths(self):
        self.write("loomex.toml", '[paths]\nmeta = ["meta"]\nflows = ["flows"]\nagents = ["agents"]\n')
        (self.root / "flows").mkdir()
        self.write("agents/check.md", "## verify\nVerify $item")
        self.write("meta/worker.meta.toml", '[agent]\nid="worker"\n[bindings.steps]\nverify="agents/check.md#verify"\n')
        loom = mock_flow(self.root, [response("worker", "verify", "done")])
        self.assertEqual("done", await loom.run("worker", {"item": "patch"}))
        self.assertEqual("Verify patch", loom.model.requests[0]["prompt"])

    async def test_paths_root_and_projects(self):
        self.write("loomex.toml", '[paths]\nroot = "workspace"\nprojects = ["alpha"]\n')
        self.write("workspace/alpha/meta/a.meta.toml", '[agent]\nid="alpha-agent"\n'
                   '[bindings]\nflow="alpha/flows/a.py"\n[bindings.steps]\ngo="alpha/agents/a.agent.md#go"\n')
        self.write("workspace/alpha/flows/a.py", "async def run(flow, inputs): return await flow.ask('go', inputs)")
        self.write("workspace/alpha/agents/a.agent.md", "## go\nRun $task")
        loom = mock_flow(self.root, [response("alpha-agent", "go", "ok")])
        self.assertEqual("ok", await loom.run("alpha-agent", {"task": "check"}))

    def test_config_schemas_and_user_extensions(self):
        self.write("loomex.toml", '[paths]\nmeta=["."]\nflows=["."]\nagents=["."]\n[x_project]\nowner="team"\n')
        self.write("leaf.agent.md", "## run\nHi")
        self.write("leaf.meta.toml", '[agent]\nid="leaf"\n[x_custom]\ntier="gold"\n')
        self.write("system_ext.toml", 'max_calls = 10\n[x_ops]\nregion = "us-west"\n')
        loom = Loom.from_config(self.root, self.root / "system_ext.toml")
        self.assertIn("leaf", loom.project.agents)

        self.write("bad.meta.toml", '[agent]\nversion="1.0"\n')
        with self.assertRaises(LoomexError) as caught:
            Project(self.root)
        self.assertEqual("invalid_project", caught.exception.code)
        (self.root / "bad.meta.toml").unlink()

        self.write("bad_system.toml", 'max_calls = 0\n')
        with self.assertRaises(LoomexError) as caught:
            Loom.from_config(self.root, self.root / "bad_system.toml")
        self.assertEqual("invalid_input", caught.exception.code)

        self.write("multi_host.toml", 'active_models = ["fast", "strong"]\n'
                   '[models.fast]\nurl="https://fast.example/v1"\nmodel="mini"\n'
                   '[models.strong]\nurl="https://strong.example/v1"\nmodel="full"\n')
        multi = Loom.from_config(self.root, self.root / "multi_host.toml")
        self.assertEqual(["mini", "full"], [m.model for m in multi.model.models])

        self.write("bad_multi.toml", 'active_models = ["missing"]\n[models.fast]\nmodel="mini"\n')
        with self.assertRaises(LoomexError) as caught:
            Loom.from_config(self.root, self.root / "bad_multi.toml")
        self.assertEqual("invalid_input", caught.exception.code)

    async def test_agent_security_allow_and_deny_policies(self):
        self.write("child.agent.md", "## run\nHi")
        self.write("child.meta.toml", '[agent]\nid="child"\n')
        self.write("parent.py", "async def run(flow, inputs): return await flow.call('child', inputs)")
        self.write("parent.meta.toml", '[agent]\nid="parent"\n[bindings]\nflow="parent.py"\n'
                   '[security]\nallowed_sub_agents=["child"]\n')
        # 1. default_policy = allow with empty allowlist permits declared child
        self.write("sec_allow.toml", 'default_policy = "allow"\n[agents.parent.allow]\nchildren = []\n')
        self.write("host.toml", 'security_file = "sec_allow.toml"\n')
        loom = Loom.from_config(self.root, self.root / "host.toml", model=ReplayModel([response("child", "run", "ok")]))
        self.assertEqual("ok", await loom.run("parent", {}))

        # 2. deny blocks child even when default_policy = allow
        self.write("sec_deny_item.toml", 'default_policy = "allow"\n[agents.parent.deny]\nchildren = ["child"]\n')
        self.write("host.toml", 'security_file = "sec_deny_item.toml"\n')
        loom = Loom.from_config(self.root, self.root / "host.toml", model=ReplayModel([]))
        with self.assertRaises(LoomexError) as caught:
            await loom.run("parent", {})
        self.assertEqual("permission_denied", caught.exception.code)

        # 3. default_policy = deny with empty allowlist denies all
        self.write("sec_strict.toml", 'default_policy = "deny"\n')
        self.write("host.toml", 'security_file = "sec_strict.toml"\n')
        loom = Loom.from_config(self.root, self.root / "host.toml", model=ReplayModel([]))
        with self.assertRaises(LoomexError) as caught:
            await loom.run("parent", {})
        self.assertEqual("permission_denied", caught.exception.code)

    async def test_prompt_only_undeclared_schema_variable_warns_and_defaults_empty(self):
        self.write("leaf.agent.md", "## run\nHello $name [$extra]")
        self.manifest(schemas={"input": {"type": "object", "properties": {"name": {"type": "string"}, "unused": {"type": "string"}}}})
        loom = mock_flow(self.root, [response("leaf", "run", "ok")])
        self.assertTrue(any("undeclared input variables" in w for w in loom.project.warnings))
        self.assertTrue(any("unused in prompts" in w for w in loom.project.warnings))
        self.assertEqual("ok", await loom.run("leaf", {"name": "Ada"}))
        self.assertEqual("Hello Ada []", loom.model.requests[0]["prompt"])

    async def test_input_and_output_vars_shorthand(self):
        self.write("leaf.agent.md", "## run\nHello $name")
        self.write("leaf.meta.toml", '[agent]\nid="leaf"\n[input.vars]\n'
                   'name = { type = "string", minLength = 2, required = true, description = "User name" }\n'
                   '[output.vars]\n'
                   'greeting = { type = "string", required = true }\n')
        loom = mock_flow(self.root, [response("leaf", "run", {"bad": 1}), response("leaf", "run", {"greeting": "hi"})])
        with self.assertRaises(LoomexError) as caught:
            await loom.run("leaf", {})
        self.assertEqual("invalid_input", caught.exception.code)
        with self.assertRaises(LoomexError) as caught:
            await loom.run("leaf", {"name": "Ada"})
        self.assertEqual("invalid_output", caught.exception.code)
        self.assertEqual({"greeting": "hi"}, await loom.run("leaf", {"name": "Ada"}))

    async def test_mcp_stdio_server_and_aclose(self):
        server_script = self.root / "mcp_echo.py"
        server_script.write_text(
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    if 'id' not in msg: continue\n"
            "    m = msg['method']\n"
            "    if m == 'initialize': res = {'protocolVersion': '2024-11-05', 'capabilities': {}}\n"
            "    elif m == 'tools/list': res = {'tools': [{'name': 'ping'}]}\n"
            "    elif m == 'tools/call': res = {'structuredContent': {'echo': msg['params']['arguments']['msg']}}\n"
            "    else: res = {}\n"
            "    print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': res}), flush=True)\n",
            encoding="utf-8",
        )
        self.write("leaf.py", "async def run(flow, inputs): return await flow.tool('mcp://echo/ping', inputs)")
        self.write("leaf.meta.toml", '[agent]\nid="leaf"\n[bindings]\nflow="leaf.py"\n'
                   '[security]\nallowed_mcp_tools=["mcp://echo/ping"]\n')
        self.write("system.toml", f'[mcp.servers.echo]\ntransport = "stdio"\ncommand = {json.dumps(sys.executable)}\n'
                   f'args = [{json.dumps(str(server_script))}]\n')
        loom = Loom.from_config(self.root, self.root / "system.toml", model=ReplayModel([]))
        try:
            self.assertEqual({"echo": "hello"}, await loom.run("leaf", {"msg": "hello"}))
        finally:
            await loom.aclose()

    async def test_rag_providers_temporal_context_and_observer(self):
        rag = SQLiteRetrievalProvider()
        rag.index("doc-1", "kb", "OVN port binding mismatch causes dropped packets.", summary="OVN binding", metadata={"env": "prod"})
        refs = await rag.query("kb", "OVN binding", detail="reference")
        self.assertEqual([{"id": "doc-1", "namespace": "kb", "score": refs[0]["score"]}], refs)
        full = await rag.fetch("doc-1")
        self.assertIn("dropped packets", full["text"])

        class FakeNode:
            node_id = "n1"
            metadata = {"tag": "llama"}
            def get_content(self):
                return "LlamaIndex full content"

        class FakeHit:
            node = FakeNode()
            score = 0.92

        class FakeRetriever:
            def retrieve(self, query):
                return [FakeHit()]

        llama = LlamaIndexRetrievalProvider(FakeRetriever())
        llama_hits = await llama.query("kb", "test", detail="summary")
        self.assertEqual("LlamaIndex full content", llama_hits[0]["summary"])
        self.assertEqual("LlamaIndex full content", (await llama.fetch("n1"))["text"])

        events = []
        class Observer:
            async def on_run_complete(self, summary):
                events.append(summary)

        ctx = LocalContext({"local": {"active": "A", "grants": ["A"], "items": [
            {"slot": "facts", "scopes": ["A"], "revision": "old", "text": "expired", "valid_until": "2020-01-01"},
            {"slot": "facts", "scopes": ["A"], "revision": "cur", "text": "active fact", "valid_from": "2020-01-01"},
        ]}})
        resolved = ctx.resolve("local", "A", {"facts"}, "2026-01-01", detail="summary")
        self.assertEqual(["cur"], [i["revision"] for i in resolved["facts"]])
        self.assertEqual("active fact", ctx.expand("cur")["text"])

        self.write("leaf.py", "async def run(flow, inputs): return await flow.tool('rag://query', {'namespace': 'kb', 'query': 'OVN'})")
        self.write("leaf.meta.toml", '[agent]\nid="leaf"\n[bindings]\nflow="leaf.py"\n'
                   '[security]\nallowed_mcp_tools=["rag://query"]\n')
        loom = Loom(self.root, ReplayModel([]), retrieval=rag, observers=[Observer()])
        try:
            out = await loom.run("leaf", {})
            self.assertEqual("doc-1", out[0]["id"])
            self.assertEqual("ok", events[0]["status"])
        finally:
            await loom.aclose()

    async def test_config_driven_embedding_and_rag_scripts(self):
        with patch("loomex.knowledge.urlopen") as send:
            send.return_value = io.BytesIO(json.dumps({"data": [{"index": 0, "embedding": [1.0, 0.0]}]}).encode())
            http_emb = HTTPEmbeddingProvider(url="https://emb.example/v1/embeddings", model="bge-m3")
            self.assertEqual([[1.0, 0.0]], await http_emb.embed(["mapo tofu"]))

        self.write("emb.py", "def embed(texts):\n"
                   "    return [[1.0, 0.0] if 'tofu' in t else [0.0, 1.0] for t in texts]\n")
        self.write("leaf.py", "async def run(flow, inputs): return await flow.tool('rag://query', inputs)")
        self.write("leaf.meta.toml", '[agent]\nid="leaf"\n[bindings]\nflow="leaf.py"\n'
                   '[security]\nallowed_mcp_tools=["rag://query"]\n')
        self.write("system.toml", '[embedding]\nprovider="script"\nmodel="bge-m3"\nscript="emb.py:embed"\n'
                   '[retrieval]\nprovider="sqlite_hybrid"\ndb_path="rag.db"\n')
        loom = Loom.from_config(self.root, self.root / "system.toml", model=ReplayModel([]))
        try:
            await loom.retrieval.aindex("r1", "food", "Classic Sichuan mapo tofu recipe", summary="Mapo tofu")
            await loom.retrieval.aindex("r2", "food", "Boiled water instructions", summary="Water")
            hits = await loom.run("leaf", {"namespace": "food", "query": "tofu", "mode": "vector"})
            self.assertEqual("r1", hits[0]["id"])
        finally:
            await loom.aclose()

        self.write("llama_factory.py",
                   "class _Node:\n    node_id = 'ln1'\n    metadata = {'src': 'llama'}\n"
                   "    def get_content(self): return 'Llama retriever text'\n"
                   "class _Hit:\n    node = _Node()\n    score = 0.88\n"
                   "class _Ret:\n    def retrieve(self, q): return [_Hit()]\n"
                   "def create(cfg): return _Ret()\n")
        self.write("sys_llama.toml", '[retrieval]\nprovider="llamaindex"\nscript="llama_factory.py:create"\n')
        loom2 = Loom.from_config(self.root, self.root / "sys_llama.toml", model=ReplayModel([]))
        try:
            hits2 = await loom2.run("leaf", {"query": "anything"})
            self.assertEqual("ln1", hits2[0]["id"])
        finally:
            await loom2.aclose()

    async def test_sales_query_fuzzy_vector_search_without_keyword_overlap(self):
        sales_dir = EXAMPLE.parent / "sales_query"
        self.write("fuzzy_emb.py",
                   "def embed(texts):\n"
                   "    out = []\n"
                   "    for t in texts:\n"
                   "        out.append([1.0, 0.0] if ('October' in t or '十月' in t) else [0.0, 1.0])\n"
                   "    return out\n")
        self.write("sys_fuzzy.toml",
                   '[embedding]\nprovider="script"\nmodel="fuzzy-test"\nscript="fuzzy_emb.py:embed"\n'
                   '[retrieval]\nprovider="sqlite_hybrid"\ndefault_namespace="sales"\n'
                   f'data_dir="{(sales_dir / "mock_data" / "docs").as_posix()}"\n'
                   'chunk_size=300\nchunk_overlap=40\n')
        loom = Loom.from_config(sales_dir, self.root / "sys_fuzzy.toml", model=ReplayModel([
            {"agent": "sales-query", "step": "answer", "result": {"answer": "12,800,000 CNY", "source_id": "sales-2026-10#c0"}}
        ]), context=LocalContext({"local": {"active": "acme", "grants": ["acme"], "items": [
            {"slot": "company_facts", "scopes": ["acme"], "revision": "f1", "text": "ACME"}
        ]}}))
        try:
            res = await loom.run("sales-query", {"question": "十月营收"})
            self.assertEqual("sales-2026-10#c0", res["source_id"])
            self.assertIn("12,800,000 CNY", loom.model.requests[0]["prompt"])
        finally:
            await loom.aclose()

    async def test_semantic_chunk_and_ingest_directory(self):
        text = "## Intro\nFirst paragraph.\n\n## Details\nSecond paragraph is longer. Third sentence here."
        chunks = semantic_chunk(text, max_chars=55, overlap=15)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertTrue(chunks[0].startswith("## Intro"))

        docs_dir = self.root / "docs"
        docs_dir.mkdir()
        (docs_dir / "q4.md").write_text(
            "---\ncompany: acme\nperiod: 2026-Q4\n---\n## Q4\nRevenue grew 15%.\n\n## Outlook\nCloud demand stays strong.\n",
            encoding="utf-8",
        )
        rag = SQLiteRetrievalProvider()
        try:
            count = ingest_directory(rag, docs_dir, namespace="finance", chunk_size=50, chunk_overlap=10)
            self.assertGreaterEqual(count, 2)
            hits = await rag.query("finance", "Cloud", filters={"company": "acme"}, detail="full")
            self.assertEqual(1, len(hits))
            self.assertEqual("q4.md", hits[0]["metadata"]["source"])
        finally:
            rag.close()


class TestCLI(unittest.TestCase):
    def command(self, *args):
        return subprocess.run([sys.executable, "-m", "loomex", *map(str, args)],
                              cwd=EXAMPLE.parents[1], capture_output=True, text=True, timeout=35)

    def test_check_run_and_diagnostics(self):
        checked = self.command("check", "--project", EXAMPLE, "--system", EXAMPLE / "mock_data" / "system.json", "--details")
        self.assertEqual(0, checked.returncode, checked.stderr)
        checked_data = json.loads(checked.stdout)
        self.assertEqual(3, len(checked_data["agents"]))
        self.assertIn("AGENT_ID", checked_data["vars"]["system"])

        vars_out = self.command("vars", "--project", EXAMPLE, "critic")
        self.assertEqual(0, vars_out.returncode, vars_out.stderr)
        vars_data = json.loads(vars_out.stdout)
        self.assertIn("Current agent ID", vars_data["system"]["AGENT_ID"])
        critic_vars = vars_data["agents"]["critic"]
        self.assertEqual("Document text to evaluate.", critic_vars["input_variables"]["text"]["description"])
        self.assertEqual(["text"], critic_vars["steps"]["evaluate"]["used_vars"])
        result = self.command("run", "doc-review", "--project", EXAMPLE, "--system", EXAMPLE / "mock_data" / "system.json",
                              "--input-file", EXAMPLE / "mock_data" / "request.json",
                              "--trace", "--timeout", "25")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(json.loads(result.stdout)["passed"])
        self.assertTrue(any(json.loads(line)["event"] == "call" for line in result.stderr.splitlines()))
        error = self.command("run", "missing", "--project", EXAMPLE)
        self.assertNotEqual(0, error.returncode)
        self.assertEqual("unknown_agent", json.loads(error.stderr)["error"])

    def test_summarize_and_doc_review_examples(self):
        examples_dir = EXAMPLE.parent
        sum_out = self.command("run", examples_dir / "summarize")
        self.assertEqual(0, sum_out.returncode, sum_out.stderr)
        self.assertIn("summary", json.loads(sum_out.stdout))

        doc_out = self.command("run", examples_dir / "doc_review", "-t")
        self.assertEqual(0, doc_out.returncode, doc_out.stderr)
        self.assertTrue(json.loads(doc_out.stdout)["passed"])

        shared_out = self.command("run", examples_dir / "shared_flow")
        self.assertEqual(0, shared_out.returncode, shared_out.stderr)
        self.assertEqual("brief", json.loads(shared_out.stdout)["mode"])

        sales_out = self.command("run", examples_dir / "sales_query")
        self.assertEqual(0, sales_out.returncode, sales_out.stderr)
        self.assertEqual("sales-2026-10", json.loads(sales_out.stdout)["source_id"])

        loop_proc = subprocess.run(
            [sys.executable, "-m", "loomex", "run", examples_dir / "summarize", "--loop"],
            cwd=EXAMPLE.parents[1],
            input="first text\nquit\n",
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(0, loop_proc.returncode, loop_proc.stderr)
        self.assertIn("summary", json.loads(loop_proc.stdout.strip()))

    def test_cli_terminates_cpu_bound_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "cpu.meta.toml").write_text('[agent]\nid="cpu"\n')
            (root / "cpu.py").write_text(
                "from pathlib import Path\nasync def run(flow, inputs):\n"
                " Path(inputs['marker']).touch()\n while True:\n  pass\n")
            marker = root / "started"
            result = self.command("run", "cpu", "--project", root, "--timeout", "10",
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

    async def test_fallback_model_retries_next_active_model(self):
        from loomex.models import FallbackModel

        async def broken(_req):
            raise LoomexError("model_error", "timeout")

        async def healthy(_req):
            return {"ok": True}

        self.assertEqual({"ok": True}, await FallbackModel([broken, healthy])({}))
