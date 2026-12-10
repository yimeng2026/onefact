"""破坏性变更批准流程的判据测试。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from onefact import approval as A
from onefact import spec as S

ROOT = Path(__file__).resolve().parents[1]


def one_ep(name="getItem"):
    return {"name": name, "method": "GET", "path": f"/i/{name}",
            "params": [{"name": "id", "in": "path", "type": "int"}]}


def make_spec(version, endpoints):
    return S.normalize({
        "api": "Shop", "version": version, "baseUrl": "https://x.test/v1",
        "types": {"Item": {"id": {"type": "int", "required": True}}},
        "endpoints": endpoints,
    })


BASE = make_spec("1.0.0", [one_ep()])
HEAD = make_spec("2.0.0", [])
HEAD_TWO = make_spec("2.0.0", [one_ep("other")])


class ApprovalCoreTest(unittest.TestCase):
    def sign(self, reviewer, *, existing=None, head=HEAD, author="bob", **kw):
        return A.create_approval(BASE, head, reviewer=reviewer,
                                 author=author, existing=existing, **kw)

    def test_fingerprint_is_order_independent(self):
        a = [{"level": "breaking", "kind": "endpoint-removed", "target": "a"},
             {"level": "breaking", "kind": "field-removed", "target": "b"}]
        self.assertEqual(A.breaking_fingerprint(a), A.breaking_fingerprint(list(reversed(a))))

    def test_one_signer_for_one_required(self):
        v = A.verify_approval(self.sign("alice"), BASE, HEAD, author="bob", reviewers_required=1)
        self.assertTrue(v["ok"], v["summary"])

    def test_two_required_rejects_one_signer(self):
        self.assertFalse(A.verify_approval(self.sign("alice"), BASE, HEAD,
                                           author="bob", reviewers_required=2)["ok"])

    def test_two_distinct_signers_pass_two_required(self):
        ap = self.sign("carol", existing=self.sign("alice"))
        v = A.verify_approval(ap, BASE, HEAD, author="bob", reviewers_required=2)
        self.assertTrue(v["ok"], v["summary"])
        self.assertEqual(v["validCount"], 2)

    def test_self_approval_rejected_at_creation(self):
        with self.assertRaises(A.ApprovalError):
            self.sign("bob", author="bob")

    def test_self_approval_rejected_at_verification(self):
        v = A.verify_approval(self.sign("alice", author=""), BASE, HEAD, author="alice")
        self.assertFalse(v["ok"])
        self.assertIn("自批", v["summary"])

    def test_head_modified_after_signing_invalidates(self):
        v = A.verify_approval(self.sign("alice"), BASE, HEAD_TWO, author="bob")
        self.assertFalse(v["ok"])
        self.assertIn("哈希不匹配", v["summary"])

    def test_breaking_list_change_invalidates_append(self):
        with self.assertRaises(A.ApprovalError):
            self.sign("carol", existing=self.sign("alice"), head=HEAD_TWO)

    def test_duplicate_reviewer_rejected(self):
        with self.assertRaises(A.ApprovalError):
            self.sign("alice", existing=self.sign("alice"))

    def test_signature_tampering_detected(self):
        ap = self.sign("alice")
        ap["approvals"][0]["comment"] = "事后改理由"
        v = A.verify_approval(ap, BASE, HEAD, author="bob")
        self.assertFalse(v["ok"])
        self.assertIn("签名校验失败", v["summary"])

    def test_whitelist_enforced(self):
        ap = self.sign("carol", existing=self.sign("alice"))
        self.assertFalse(A.verify_approval(ap, BASE, HEAD, author="bob",
                                           reviewers_required=2,
                                           allowed_reviewers=["dave"])["ok"])
        self.assertTrue(A.verify_approval(ap, BASE, HEAD, author="bob",
                                          reviewers_required=2,
                                          allowed_reviewers=["alice", "carol"])["ok"])

    def test_creation_is_deterministic(self):
        self.assertEqual(self.sign("alice", date="2026-12-10"),
                         self.sign("alice", date="2026-12-10"))

    def test_no_breaking_change_needs_only_minor(self):
        from onefact import diff as D
        new = make_spec("1.1.0", [one_ep(), one_ep("list")])
        d = D.diff_specs(BASE, new)
        self.assertEqual(D.check_version(BASE, new, d)["required"], D.MINOR)


class GateWithApprovalTest(unittest.TestCase):
    def write_specs(self, d):
        d.mkdir(parents=True, exist_ok=True)
        (d / "base.json").write_text(json.dumps(BASE), encoding="utf-8")
        (d / "head.json").write_text(json.dumps(HEAD), encoding="utf-8")

    def test_no_approval_file_is_backward_compatible(self):
        from onefact.ci import gate_with_approval
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.write_specs(d)
            r = gate_with_approval(d / "base.json", d / "head.json", approval_path=None)
            self.assertTrue(r["ok"])
            self.assertFalse(r["approvalRequired"])

    def test_approval_file_required_then_enforced(self):
        from onefact.ci import gate_with_approval
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.write_specs(d)
            r = gate_with_approval(d / "base.json", d / "head.json",
                                   approval_path=d / "none.json", reviewers_required=2)
            self.assertFalse(r["ok"])
            self.assertTrue(r["approvalRequired"])
            a = A.create_approval(BASE, HEAD, reviewer="alice", author="bob")
            ap = A.create_approval(BASE, HEAD, reviewer="carol", author="bob", existing=a)
            A.save_approval(ap, str(d / "appr.json"))
            r2 = gate_with_approval(d / "base.json", d / "head.json",
                                    approval_path=d / "appr.json",
                                    author="bob", reviewers_required=2)
            self.assertTrue(r2["ok"], r2["summary"])


class CLITest(unittest.TestCase):
    def run_cli(self, *args):
        r = subprocess.run([sys.executable, "-m", "onefact.cli", *args],
                           cwd=ROOT, capture_output=True, text=True)
        return r.returncode

    def test_approve_then_check_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "base.json").write_text(json.dumps(BASE), encoding="utf-8")
            (d / "head.json").write_text(json.dumps(HEAD), encoding="utf-8")
            base, head, ap = (str(d / "base.json"), str(d / "head.json"),
                              str(d / "appr.json"))
            a1 = ["approve", "--prev", base, "--spec", head, "--reviewer", "alice",
                  "--author", "bob", "--date", "2026-12-10", "--out", ap]
            a2 = ["approve", "--prev", base, "--spec", head, "--reviewer", "carol",
                  "--author", "bob", "--date", "2026-12-10", "--out", ap, "--append"]
            chk = ["check", "--prev", base, "--spec", head, "--approval", ap,
                   "--author", "bob", "--reviewers-required", "2",
                   "--allow-reviewer", "alice", "--allow-reviewer", "carol"]
            self.assertEqual(self.run_cli(*a1), 0)
            self.assertEqual(self.run_cli(*a2), 0)
            self.assertEqual(self.run_cli(*chk), 0)
            bad = ["alice" if x == "bob" else x for x in chk]
            self.assertEqual(self.run_cli(*bad), 1)


if __name__ == "__main__":
    unittest.main()
