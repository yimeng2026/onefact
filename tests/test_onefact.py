"""OneFact 判据测试：规格校验、diff 门禁、同源编译、胶囊闭环。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from onefact import compile as COMP
from onefact import diff as D
from onefact import spec as S

ROOT = Path(__file__).resolve().parent.parent


def base_spec(**over):
    d = {
        "api": "Shop", "version": "1.0.0", "baseUrl": "https://x.test/v1",
        "types": {"Item": {"id": {"type": "int", "required": True},
                           "name": {"type": "str", "required": True}}},
        "endpoints": [
            {"name": "getItem", "method": "GET", "path": "/items/{id}",
             "params": [{"name": "id", "in": "path", "type": "int"}], "returns": "Item"},
        ],
    }
    d.update(over)
    return S.normalize(d)


class SpecTest(unittest.TestCase):
    def test_normalize_and_hash_stable(self):
        s = base_spec()
        self.assertEqual(S.spec_hash(s), S.spec_hash(base_spec()))
        # source 是元数据，存在规格里但不进哈希：换文件名不影响契约身份
        self.assertEqual(S.spec_hash(s), S.spec_hash(S.normalize(
            json.loads(json.dumps({k: v for k, v in s.items() if k != "schema"})), source="other.json")))

    def test_reject_unknown_type(self):
        with self.assertRaises(S.SpecError):
            base_spec(types={"Item": {"x": {"type": "Ghost"}}})

    def test_reject_bad_version(self):
        with self.assertRaises(S.SpecError):
            base_spec(version="1.0")

    def test_reject_duplicate_endpoint(self):
        ep = base_spec()["endpoints"][0]
        with self.assertRaises(S.SpecError):
            base_spec(endpoints=[ep, ep])

    def test_load_spec_from_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "s.json"
            p.write_text(json.dumps(base_spec(), ensure_ascii=False), encoding="utf-8")
            self.assertEqual(S.load_spec(p)["api"], "Shop")


class DiffTest(unittest.TestCase):
    def test_remove_endpoint_is_breaking(self):
        a = base_spec()
        b = base_spec(version="2.0.0", endpoints=[])
        d = D.diff_specs(a, b)
        self.assertEqual(d["requiredBump"], D.BREAKING)

    def test_add_optional_param_is_minor(self):
        a = base_spec()
        b = base_spec(version="1.1.0", endpoints=[dict(
            a["endpoints"][0], params=a["endpoints"][0]["params"] + [
                {"name": "verbose", "in": "query", "type": "bool", "required": False}])])
        self.assertEqual(D.diff_specs(a, b)["requiredBump"], D.MINOR)

    def test_add_required_param_is_breaking(self):
        a = base_spec()
        b = base_spec(version="2.0.0", endpoints=[dict(
            a["endpoints"][0], params=a["endpoints"][0]["params"] + [
                {"name": "token", "in": "header", "type": "str", "required": True}])])
        self.assertEqual(D.diff_specs(a, b)["requiredBump"], D.BREAKING)

    def test_param_type_change_is_breaking(self):
        a = base_spec()
        ep = json.loads(json.dumps(a["endpoints"][0]))
        ep["params"][0]["type"] = "str"
        b = base_spec(version="2.0.0", endpoints=[ep])
        self.assertEqual(D.diff_specs(a, b)["requiredBump"], D.BREAKING)

    def test_doc_only_is_patch(self):
        a = base_spec()
        b = base_spec(version="1.0.1", endpoints=[dict(a["endpoints"][0], doc="改了说明")])
        self.assertEqual(D.diff_specs(a, b)["requiredBump"], D.PATCH)

    def test_gate_rejects_understated_version(self):
        a = base_spec()
        b = base_spec(version="1.0.1", endpoints=[])  # 删端点却只升 patch
        g = D.check_version(a, b)
        self.assertFalse(g["ok"])
        self.assertEqual(g["required"], D.BREAKING)

    def test_gate_accepts_honest_major(self):
        a = base_spec()
        b = base_spec(version="2.0.0", endpoints=[])
        self.assertTrue(D.check_version(a, b)["ok"])


class CompileTest(unittest.TestCase):
    def test_deterministic(self):
        s = base_spec()
        a = {n: COMP.compile_sdk(s) for n in ["x"]}
        b = {n: COMP.compile_sdk(s) for n in ["x"]}
        self.assertEqual(a, b)
        self.assertEqual(COMP.compile_sdk(s), COMP.compile_sdk(base_spec()))

    def test_generated_tests_pass(self):
        s = base_spec()
        with tempfile.TemporaryDirectory() as td:
            digests = COMP.compile_all(s, td)
            self.assertEqual(set(digests),
                             {"client.py", "test_contract.py", "CHANGELOG.md", "spec.snapshot.json"})
            r = subprocess.run([sys.executable, "-m", "unittest", "test_contract", "-q"],
                               cwd=td, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_changelog_lists_breaking(self):
        a, b = base_spec(), base_spec(version="2.0.0", endpoints=[])
        md = COMP.compile_changelog(a, b)
        self.assertIn("破坏性变更", md)
        self.assertIn("endpoint-removed", md)

    def test_changelog_no_date_is_deterministic(self):
        s = base_spec()
        self.assertEqual(COMP.compile_changelog(None, s),
                         COMP.compile_changelog(None, s))


class CapsuleChainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_compile_check_snapshot_verify_replay(self):
        spec = self.base / "spec.json"
        # init
        rc = subprocess.run([sys.executable, "-m", "onefact.cli", "init",
                             "--out", str(spec), "--force"],
                            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        # snapshot（内含 compile）
        cap = self.base / "v1.capsule"
        build = self.base / "build"
        rc = subprocess.run([sys.executable, "-m", "onefact.cli", "snapshot",
                             "--spec", str(spec), "--out", str(build),
                             "--capsule", str(cap), "--root", str(ROOT)],
                            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        self.assertTrue(cap.is_file())
        # verify
        rc = subprocess.run([sys.executable, "-m", "onefact.cli", "verify",
                             str(cap), "--root", str(ROOT), "--anchors"],
                            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        self.assertTrue(json.loads(rc.stdout)["ok"])
        # replay（用 capsule 内核）
        env = dict(os.environ)
        cap_home = str(ROOT.parent / "ai-capsule")
        env["PYTHONPATH"] = cap_home + os.pathsep + env.get("PYTHONPATH", "")
        rc = subprocess.run([sys.executable, "-m", "capsule.cli", "replay",
                             str(cap), "--work-dir", str(self.base / "replay"),
                             "--root", str(ROOT)],
                            cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        result = json.loads(rc.stdout)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["mismatches"], [])
        self.assertIn("spec.snapshot.json", result["parametersRestored"])

    def test_check_command_gate_exit_code(self):
        old = self.base / "old.json"
        new = self.base / "new.json"
        old.write_text(json.dumps(base_spec(), ensure_ascii=False), encoding="utf-8")
        new.write_text(json.dumps(base_spec(version="1.0.1", endpoints=[]),
                                  ensure_ascii=False), encoding="utf-8")
        rc = subprocess.run([sys.executable, "-m", "onefact.cli", "check",
                             "--spec", str(new), "--prev", str(old)],
                            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(rc.returncode, 1)  # 门禁拒绝：破坏性却只升 patch
        self.assertFalse(json.loads(rc.stdout)["gate"]["ok"])


if __name__ == "__main__":
    unittest.main()
