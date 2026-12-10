"""CI 门禁判定：给两份规格，输出 GitHub Actions 可直接用的结论。

这个模块刻意不依赖 GitHub API / 环境变量，纯函数好测试：
CI 脚本只负责喂路径，判定逻辑在这里，本地 `python -m onefact.ci` 能跑同样的话。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import approval as A
from . import diff as D
from . import spec as S


def gate(base_path: str | Path, head_path: str | Path) -> dict[str, Any]:
    """对比基线与 PR 规格，返回结构化门禁结论。

    ok=True 允许合并；ok=False 拒绝（破坏性变更未升 major）。
    """
    base = S.load_spec(base_path)
    head = S.load_spec(head_path)
    d = D.diff_specs(base, head)
    g = D.check_version(base, head, d)
    breaking = [c for c in d["changes"] if c["level"] == D.BREAKING]
    added = [c for c in d["changes"] if c["level"] == D.MINOR]
    patch = [c for c in d["changes"] if c["level"] == D.PATCH]
    return {
        "ok": g["ok"],
        "version": f"{base['version']} → {head['version']}",
        "requiredBump": d["requiredBump"],
        "actualBump": g["actual"],
        "gateMessage": g["message"],
        "breaking": breaking,
        "added": added,
        "patch": patch,
        "summary": (
            f"契约门禁：{g['message']}。破坏性 {len(breaking)} / 新增 {len(added)} / 修订 {len(patch)}。"
        ),
    }


def gate_with_approval(base_path: str | Path, head_path: str | Path, *,
                       approval_path: str | Path | None = None,
                       author: str = "", reviewers_required: int = 1,
                       allowed_reviewers: list[str] | None = None) -> dict[str, Any]:
    """在 semver 门禁之上叠加批准判据。

    仅当 require（调用方决定，传了 approval_path 或显式开关）时才检查批准；
    没有破坏性变更时批准不是必需的。这样老仓库零配置仍能用。
    """
    r = gate(base_path, head_path)
    r["approvalRequired"] = approval_path is not None and bool(r["breaking"])
    if r["approvalRequired"]:
        base, head = S.load_spec(base_path), S.load_spec(head_path)
        try:
            approval = A.load_approval(str(approval_path))
            v = A.verify_approval(approval, base, head, author=author,
                                  reviewers_required=reviewers_required,
                                  allowed_reviewers=allowed_reviewers)
        except A.ApprovalError as e:
            v = {"ok": False, "reasons": [str(e)], "validReviewers": [],
                 "validCount": 0, "breakingCount": len(r["breaking"]),
                 "fingerprint": "", "summary": f"批准文件不可用：{e}"}
        r["approval"] = v
        r["ok"] = r["ok"] and v["ok"]
        r["summary"] += f" {v['summary']}"
    return r


def annotate(result: dict[str, Any]) -> str:
    """生成 GitHub Step Summary 的 Markdown。"""
    icon = "✅" if result["ok"] else "❌"
    lines = [f"## {icon} OneFact 契约门禁", "", result["summary"], "",
             f"- 版本：{result['version']}",
             f"- 要求递增：{result['requiredBump']} / 实际：{result['actualBump']}", ""]
    for key, title in (("breaking", "破坏性变更"), ("added", "向下兼容新增"), ("patch", "修订")):
        items = result[key]
        if items:
            lines += [f"### {title}（{len(items)}）", ""]
            lines += [f"- `{c['target']}` — {c['detail']}" for c in items]
            lines.append("")
    if "approvalRequired" in result and result["approvalRequired"]:
        v = result.get("approval", {})
        lines += [f"- 批准：{'通过' if v.get('ok') else '未通过'} — "
                  f"有效 {v.get('validCount', 0)} 名 / 需 {v.get('reviewersRequired', 1)} 名", ""]
    if not result["ok"]:
        lines += ["> 破坏性变更必须升 major 版本，并按团队要求取得有效批准。", ""]
    return "\n".join(lines)


def main() -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="python -m onefact.ci", description="OneFact 契约门禁判定")
    ap.add_argument("--base", required=True, help="基线规格（main 分支）")
    ap.add_argument("--head", required=True, help="PR 规格")
    ap.add_argument("--markdown", action="store_true", help="输出 Markdown 而非 JSON")
    ap.add_argument("--approval", default="", help="批准文件（破坏性变更时校验）")
    ap.add_argument("--author", default="", help="变更作者，禁止其自批")
    ap.add_argument("--reviewers-required", type=int, default=1, help="需要的有效批准人数")
    ap.add_argument("--allow-reviewer", action="append", default=[],
                    help="批准人白名单，可多次；给了则只认名单内的人")
    a = ap.parse_args()
    try:
        r = gate_with_approval(a.base, a.head, approval_path=a.approval or None,
                               author=a.author, reviewers_required=a.reviewers_required,
                               allowed_reviewers=a.allow_reviewer or None)
    except S.SpecError as e:
        print(f"** 规格不合法：{e}", file=sys.stderr)
        return 2
    print(annotate(r) if a.markdown else json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
