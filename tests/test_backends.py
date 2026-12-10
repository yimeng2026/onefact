"""v1.2 判据：多语言同源编译、确定性、真实工具链可编译、胶囊重放一致。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from onefact import compile as COMP
from onefact import spec as S
from onefact.backends import BACKENDS, compile_backend

ROOT = Path(__file__).resolve().parent.parent


def multi_spec(**over):
    d = {
        "api": "Shop", "version": "1.0.0", "baseUrl": "https://x.test/v1",
        "types": {"Item": {
            "id": {"type": "int", "required": True},
            "name": {"type": "str", "required": True},
            "tags": {"type": "list[str]", "required": False},
        }},
        "endpoints": [
            {"name": "getItem", "method": "GET", "path": "/items/{id}",
             "params": [{"name": "id", "in": "path", "type": "int"}], "returns": "Item"},
            {"name": "listItems", "method": "GET", "path": "/items",
             "params": [{"name": "limit", "in": "query", "type": "int", "required": False}],
             "returns": "list[Item]"},
            {"name": "addItem", "method": "POST", "path": "/items",
             "params": [{"name": "name", "in": "body", "type": "str"},
                        {"name": "tags", "in": "body", "type": "list[str]", "required": False}]},
        ],
    }
    d.update(over)
    return S.normalize(d)


class BackendTest(unittest.TestCase):
    def test_all_backends_registered(self):
        for lang in ("typescript", "ts", "go", "golang"):
            self.assertIn(lang, BACKENDS)

    def test_unknown_backend_rejected(self):
        with self.assertRaises(ValueError):
            compile_backend("rust", multi_spec())

    def test_deterministic_all_languages(self):
        s = multi_spec()
        for lang in ("typescript", "go"):
            self.assertEqual(compile_backend(lang, s), compile_backend(lang, multi_spec()))

    def test_shared_spec_hash_across_languages(self):
        """三语言产物都嵌同一个 spec hash——同源编译的可验证证据。"""
        s = multi_spec()
        h = S.spec_hash(s)
        py = COMP.compile_sdk(s)
        ts = "".join(compile_backend("typescript", s).values())
        go = "".join(compile_backend("go", s).values())
        self.assertIn(h, py)
        self.assertIn(h, ts)
        self.assertIn(h, go)

    def test_go_compiles_with_real_toolchain(self):
        if not shutil.which("go"):
            self.skipTest("无 go 工具链")
        s = multi_spec()
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for name, text in compile_backend("go", s).items():
                (d / name).write_text(text, encoding="utf-8")
            (d / "go.mod").write_text("module shopapi\n\ngo 1.21\n", encoding="utf-8")
            v = subprocess.run(["go", "vet", "./..."], cwd=d, capture_output=True, text=True)
            self.assertEqual(v.returncode, 0, v.stderr)
            b = subprocess.run(["go", "build", "./..."], cwd=d, capture_output=True, text=True)
            self.assertEqual(b.returncode, 0, b.stderr)

    def test_ts_syntax_with_node(self):
        if not shutil.which("node"):
            self.skipTest("无 node 工具链")
        s = multi_spec()
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for name, text in compile_backend("typescript", s).items():
                (d / name).write_text(text, encoding="utf-8")
            for name in ("types.ts", "client.ts"):
                r = subprocess.run(["node", "--experimental-strip-types", "--check", name],
                                   cwd=d, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_compile_all_langs_layout(self):
        s = multi_spec()
        with tempfile.TemporaryDirectory() as td:
            digests = COMP.compile_all(s, td, langs=("python", "typescript", "go"))
            for expected in ("client.py", "test_contract.py", "CHANGELOG.md",
                             "spec.snapshot.json", "typescript/types.ts",
                             "typescript/client.ts", "go/model.go", "go/client.go"):
                self.assertIn(expected, digests)
            # 确定性
            self.assertEqual(digests, COMP.compile_all(s, td, langs=("python", "typescript", "go")))


class MultiLangCapsuleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_snapshot_replays_all_languages(self):
        spec = self.d / "spec.json"
        spec.write_text(json.dumps(multi_spec(), ensure_ascii=False), encoding="utf-8")
        cap = self.d / "v.capsule"
        build = self.d / "build"
        r = subprocess.run([sys.executable, "-m", "onefact.cli", "snapshot",
                            "--spec", str(spec), "--out", str(build), "--capsule", str(cap),
                            "--root", str(ROOT), "--lang", "typescript", "--lang", "go"],
                           cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        env = dict(os.environ)
        cap_home = str(ROOT.parent / "ai-capsule")
        env["PYTHONPATH"] = cap_home + os.pathsep + env.get("PYTHONPATH", "")
        rr = subprocess.run([sys.executable, "-m", "capsule.cli", "replay",
                             str(cap), "--work-dir", str(self.d / "replay"), "--root", str(ROOT)],
                            cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(rr.returncode, 0, rr.stderr)
        result = json.loads(rr.stdout)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["signatureChecked"], 8)
        self.assertEqual(result["mismatches"], [])
        # 硬证据：重放出的三语言产物都在
        out = self.d / "replay" / "replay-out"
        for f in ("client.py", "typescript/client.ts", "go/client.go"):
            self.assertTrue((out / f).is_file(), f"缺 {f}")


if __name__ == "__main__":
    unittest.main()
