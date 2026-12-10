"""CI 门禁判定：给两份规格，输出 GitHub Actions 可直接用的结论。

这个模块刻意不依赖 GitHub API / 环境变量，纯函数好测试：
CI 脚本只负责喂路径，判定逻辑在这里，本地 `python -m onefact.ci` 能跑同样的话。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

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
    if not result["ok"]:
        lines += ["> 破坏性变更必须升 major 版本。请修改 version 后重跑。", ""]
    return "\n".join(lines)


def main() -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="python -m onefact.ci", description="OneFact 契约门禁判定")
    ap.add_argument("--base", required=True, help="基线规格（main 分支）")
    ap.add_argument("--head", required=True, help="PR 规格")
    ap.add_argument("--markdown", action="store_true", help="输出 Markdown 而非 JSON")
    a = ap.parse_args()
    try:
        r = gate(a.base, a.head)
    except S.SpecError as e:
        print(f"** 规格不合法：{e}", file=sys.stderr)
        return 2
    print(annotate(r) if a.markdown else json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
