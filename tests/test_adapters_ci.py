"""v1.1 判据：OpenAPI 适配的有损报告、CI 门禁的通过/拒绝两路径。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from onefact import ci as CI
from onefact.adapters import AdapterError, adapt_openapi
from onefact import spec as S

ROOT = Path(__file__).resolve().parent.parent


def oa_doc(**over):
    d = {
        "openapi": "3.0.3",
        "info": {"title": "Pet Store", "version": "1.0.0"},
        "servers": [{"url": "https://api.pet.test/v1"}],
        "components": {"schemas": {
            "Pet": {"type": "object", "required": ["id", "name"], "properties": {
                "id": {"type": "integer"}, "name": {"type": "string"},
                "tag": {"type": "string"},
            }},
        }},
        "paths": {"/pets/{id}": {"get": {
            "operationId": "getPet",
            "parameters": [{"name": "id", "in": "path", "required": True,
                            "schema": {"type": "integer"}}],
            "responses": {"200": {"content": {"application/json": {
                "schema": {"$ref": "#/components/schemas/Pet"}}}},
                          "404": {"description": "no"}},
        }}},
    }
    d.update(over)
    return d


def base_spec(**over):
    d = {"api": "Shop", "version": "1.0.0",
         "types": {"Item": {"id": {"type": "int", "required": True}}},
         "endpoints": [{"name": "getItem", "method": "GET", "path": "/items/{id}",
                        "params": [{"name": "id", "in": "path", "type": "int"}]}]}
    d.update(over)
    return S.normalize(d)


class OpenAPIAdapterTest(unittest.TestCase):
    def test_basic_adapt(self):
        s, losses = adapt_openapi(oa_doc())
        self.assertEqual(s["api"], "Pet_Store")  # title 清洗为合法标识符
        self.assertEqual(s["version"], "1.0.0")
        self.assertEqual(s["baseUrl"], "https://api.pet.test/v1")
        self.assertEqual(s["types"]["Pet"]["id"]["type"], "int")
        self.assertTrue(s["types"]["Pet"]["id"]["required"])
        self.assertFalse(s["types"]["Pet"]["tag"]["required"])
        self.assertEqual(s["endpoints"][0]["name"], "getPet")
        self.assertEqual(s["endpoints"][0]["returns"], "Pet")
        self.assertEqual(s["endpoints"][0]["errors"], [404])
        self.assertEqual(losses, [])

    def test_ref_and_array_response(self):
        resp = {"200": {"content": {"application/json": {"schema": {
            "type": "array", "items": {"$ref": "#/components/schemas/Pet"}}}}}}
        op = {"operationId": "listPets", "responses": resp}
        doc = oa_doc(paths={"/pets": {"get": op}})
        s, _ = adapt_openapi(doc)
        self.assertEqual(s["endpoints"][0]["returns"], "list[Pet]")

    def test_request_body_expands_ref(self):
        op = {"operationId": "addPet",
              "requestBody": {"content": {"application/json": {"schema": {
                  "$ref": "#/components/schemas/Pet"}}}},
              "responses": {"201": {"description": "ok"}}}
        doc = oa_doc(paths={"/pets": {"post": op}})
        s, losses = adapt_openapi(doc)
        body = [p for p in s["endpoints"][0]["params"] if p["in"] == "body"]
        self.assertEqual([p["name"] for p in body], ["id", "name", "tag"])
        self.assertTrue(any("requestBody" in x for x in losses))

    def test_lossy_notes_recorded_not_silent(self):
        doc = oa_doc()
        doc["components"]["schemas"]["Pet"]["properties"]["tag"]["enum"] = ["a", "b"]
        s, losses = adapt_openapi(doc)
        self.assertTrue(any("enum" in x for x in losses))

    def test_oneof_degrades_to_any_with_note(self):
        doc = oa_doc()
        doc["components"]["schemas"]["Pet"]["properties"]["x"] = {
            "oneOf": [{"type": "string"}, {"type": "integer"}]}
        s, losses = adapt_openapi(doc)
        self.assertEqual(s["types"]["Pet"]["x"]["type"], "any")
        self.assertTrue(any("oneOf" in x for x in losses))

    def test_version_normalized(self):
        doc = oa_doc(info={"title": "X", "version": "2.1"})
        s, losses = adapt_openapi(doc)
        self.assertEqual(s["version"], "2.1.0")
        self.assertTrue(any("归一化" in x for x in losses))

    def test_reject_non_v3(self):
        with self.assertRaises(AdapterError):
            adapt_openapi({"openapi": "2.0", "info": {"title": "X", "version": "1.0.0"}})

    def test_no_operation_id_generated(self):
        doc = oa_doc(paths={"/items/{id}": {"get": {"responses": {"200": {"description": "ok"}}}}})
        s, _ = adapt_openapi(doc)
        self.assertEqual(s["endpoints"][0]["name"], "get__items__id_")

    def test_adapt_command_cli(self):
        with tempfile.TemporaryDirectory() as td:
            oa = Path(td) / "oa.json"
            out = Path(td) / "spec.json"
            oa.write_text(json.dumps(oa_doc()), encoding="utf-8")
            r = subprocess.run([sys.executable, "-m", "onefact.cli", "adapt",
                                "--openapi", str(oa), "--out", str(out)],
                               cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["api"], "Pet_Store")
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["api"], "Pet_Store")

    def test_strict_mode_fails_on_lossy(self):
        with tempfile.TemporaryDirectory() as td:
            oa = Path(td) / "oa.json"
            doc = oa_doc()
            doc["components"]["schemas"]["Pet"]["properties"]["tag"]["enum"] = ["a"]
            oa.write_text(json.dumps(doc), encoding="utf-8")
            r = subprocess.run([sys.executable, "-m", "onefact.cli", "adapt",
                                "--openapi", str(oa), "--out", str(Path(td) / "s.json"),
                                "--strict"], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)  # 有丢弃 → strict 拒绝


class CIGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, spec):
        p = self.d / name
        p.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return p

    def test_breaking_without_major_rejected(self):
        b = self.write("b.json", base_spec())
        h = self.write("h.json", base_spec(version="1.0.1", endpoints=[]))
        g = CI.gate(b, h)
        self.assertFalse(g["ok"])
        self.assertEqual(g["requiredBump"], "breaking")
        self.assertEqual(g["actualBump"], "patch")
        self.assertEqual(g["breaking"][0]["kind"], "endpoint-removed")

    def test_breaking_with_major_accepted(self):
        b = self.write("b.json", base_spec())
        h = self.write("h.json", base_spec(version="2.0.0", endpoints=[]))
        self.assertTrue(CI.gate(b, h)["ok"])

    def test_minor_add_accepted(self):
        b = self.write("b.json", base_spec())
        h = self.write("h.json", base_spec(version="1.1.0", endpoints=base_spec()["endpoints"] + [
            {"name": "list", "method": "GET", "path": "/items"}]))
        g = CI.gate(b, h)
        self.assertTrue(g["ok"])
        self.assertEqual(g["requiredBump"], "minor")

    def test_annotate_markdown(self):
        b = self.write("b.json", base_spec())
        h = self.write("h.json", base_spec(version="1.0.1", endpoints=[]))
        md = CI.annotate(CI.gate(b, h))
        self.assertIn("❌", md)
        self.assertIn("破坏性变更", md)
        self.assertIn("必须升 major", md)

    def test_ci_exit_codes(self):
        b = self.write("b.json", base_spec())
        h_ok = self.write("ok.json", base_spec(version="2.0.0", endpoints=[]))
        h_bad = self.write("bad.json", base_spec(version="1.0.1", endpoints=[]))
        ok = subprocess.run([sys.executable, "-m", "onefact.ci", "--base", str(b), "--head", str(h_ok)],
                            cwd=ROOT, capture_output=True, text=True)
        bad = subprocess.run([sys.executable, "-m", "onefact.ci", "--base", str(b), "--head", str(h_bad)],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(bad.returncode, 1)


if __name__ == "__main__":
    unittest.main()
