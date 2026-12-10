"""OneFact CLI：一份规格，同源编译 SDK/测试/changelog，diff 门禁，胶囊封存。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import compile as COMP
from . import diff as D
from . import spec as S

EXAMPLE: dict = {
    "api": "PetStore",
    "version": "1.0.0",
    "baseUrl": "https://api.example.com/v1",
    "types": {
        "Pet": {
            "id": {"type": "int", "required": True},
            "name": {"type": "str", "required": True},
            "tag": {"type": "str", "required": False},
        }
    },
    "endpoints": [
        {"name": "getPet", "method": "GET", "path": "/pets/{id}",
         "params": [{"name": "id", "in": "path", "type": "int"}],
         "returns": "Pet", "doc": "按 id 取宠物"},
        {"name": "listPets", "method": "GET", "path": "/pets",
         "params": [{"name": "limit", "in": "query", "type": "int", "required": False}],
         "returns": "list[Pet]"},
    ],
}


def _out(d: dict) -> None:
    print(json.dumps(d, ensure_ascii=False, indent=1))


def cmd_adapt(a: argparse.Namespace) -> int:
    from .adapters import AdapterError, load_openapi
    try:
        spec_obj, losses = load_openapi(a.openapi, api_name=a.api, version=a.version)
    except (AdapterError, S.SpecError) as e:
        print(f"** 适配失败：{e}", file=sys.stderr)
        return 2
    p = Path(a.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(spec_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _out({"spec": str(p), "api": spec_obj["api"], "version": spec_obj["version"],
          "endpoints": len(spec_obj["endpoints"]), "types": len(spec_obj["types"]),
          "lossyNotes": losses})
    return 1 if (a.strict and losses) else 0


def cmd_init(a: argparse.Namespace) -> int:
    p = Path(a.out)
    if p.exists() and not a.force:
        print(f"** {p} 已存在，加 --force 覆盖", file=sys.stderr)
        return 2
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(EXAMPLE, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _out({"spec": str(p), "api": EXAMPLE["api"], "version": EXAMPLE["version"]})
    return 0


def cmd_compile(a: argparse.Namespace) -> int:
    try:
        spec = S.load_spec(a.spec)
        old = S.load_spec(a.prev) if a.prev else None
    except S.SpecError as e:
        print(f"** 规格不合法：{e}", file=sys.stderr)
        return 2
    # --lang 是「额外语言」：python 始终生成，除非显式 --no-python
    base = () if a.no_python else ("python",)
    langs = tuple(dict.fromkeys(base + tuple(a.lang)))
    digests = COMP.compile_all(spec, a.out, old=old, date=a.date, langs=langs)
    _out({"out": str(a.out), "version": spec["version"], "specSha256": S.spec_hash(spec),
          "langs": list(langs), "products": digests})
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    try:
        old, new = S.load_spec(a.prev), S.load_spec(a.spec)
    except S.SpecError as e:
        print(f"** 规格不合法：{e}", file=sys.stderr)
        return 2
    if getattr(a, "approval", None):
        from .ci import gate_with_approval
        r = gate_with_approval(a.prev, a.spec, approval_path=a.approval,
                               author=a.author, reviewers_required=a.reviewers_required,
                               allowed_reviewers=a.allow_reviewer or None)
        _out(r)
        return 0 if r["ok"] else 1
    d = D.diff_specs(old, new)
    gate = D.check_version(old, new, d)
    _out({"diff": d, "gate": gate})
    return 0 if gate["ok"] else 1


def cmd_approve(a: argparse.Namespace) -> int:
    from .approval import (ApprovalError, create_approval, load_approval, save_approval)
    try:
        base, head = S.load_spec(a.prev), S.load_spec(a.spec)
        existing = load_approval(a.out) if a.append and Path(a.out).is_file() else None
        approval = create_approval(base, head, reviewer=a.reviewer, comment=a.comment,
                                   date=a.date, author=a.author, existing=existing)
        save_approval(approval, a.out)
    except (S.SpecError, ApprovalError) as e:
        print(f"** 批准失败：{e}", file=sys.stderr)
        return 2
    from .approval import verify_approval
    v = verify_approval(approval, base, head, author=a.author,
                        reviewers_required=a.reviewers_required)
    _out({"file": a.out, "version": f"{base['version']} → {head['version']}",
          "reviewers": [x["reviewer"] for x in approval["approvals"]],
          "signatureCheck": v["ok"], "summary": v["summary"]})
    return 0


def cmd_snapshot(a: argparse.Namespace) -> int:
    from .capsule_bridge import snapshot
    root = Path(a.root).resolve() if a.root else Path.cwd().resolve()
    try:
        spec = S.load_spec(a.spec)
        prev = Path(a.prev) if a.prev else None
        spec_rel = ""
        try:
            spec_rel = str(Path(a.spec).resolve().relative_to(root)).replace("\\", "/")
        except ValueError:
            pass  # 规格在仓库外：仍可封存，只是不作为锚点
        base = () if a.no_python else ("python",)
        langs = tuple(dict.fromkeys(base + tuple(a.lang)))
        cap = snapshot(Path(a.spec), Path(a.out), Path(a.capsule), root=root,
                       prev_path=prev, date=a.date, spec_rel=spec_rel, langs=langs)
    except (S.SpecError, RuntimeError) as e:
        print(f"** 封存失败：{e}", file=sys.stderr)
        return 2
    _out({"capsule": str(cap), "sizeKB": round(cap.stat().st_size / 1024, 1),
          "version": spec["version"], "specSha256": S.spec_hash(spec)})
    return 0


def cmd_verify(a: argparse.Namespace) -> int:
    from .capsule_bridge import _load_capsule
    C = _load_capsule()
    root = Path(a.root).resolve() if a.root else None
    r = C.verify(Path(a.capsule), root=root, check_anchors=a.anchors, check_environment=a.env)
    _out(r)
    return 0 if r["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="onefact",
        description="OneFact：规格单一事实源 → SDK/测试/changelog 同源编译 + 契约门禁 + 胶囊封存。")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ad = sub.add_parser("adapt", help="OpenAPI 3.x JSON → OneFact 规格（有损，报告丢弃项）")
    ad.add_argument("--openapi", required=True, help="OpenAPI 3.x JSON 文件")
    ad.add_argument("--out", required=True, help="输出的 OneFact 规格 JSON")
    ad.add_argument("--api", default="", help="覆盖 api 名")
    ad.add_argument("--version", default="", help="覆盖版本号")
    ad.add_argument("--strict", action="store_true", help="有语义丢弃时退出码 1（CI 用）")
    ad.set_defaults(fn=cmd_adapt)

    i = sub.add_parser("init", help="生成示例规格")
    i.add_argument("--out", required=True)
    i.add_argument("--force", action="store_true")
    i.set_defaults(fn=cmd_init)

    c = sub.add_parser("compile", help="从规格同源编译 SDK/测试/changelog")
    c.add_argument("--spec", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--prev", default="", help="上一版规格（生成 CHANGELOG diff）")
    c.add_argument("--date", default="", help="发布日（显式传入以保证确定性；缺省省略）")
    c.add_argument("--lang", action="append", default=[],
                   help="额外 SDK 语言：typescript/ts/go；可多次，python 始终生成")
    c.add_argument("--no-python", action="store_true", help="不生成 Python SDK（默认生成）")
    c.set_defaults(fn=cmd_compile)

    k = sub.add_parser("check", help="diff 判破坏性变更 + semver 门禁 (+批准)")
    k.add_argument("--spec", required=True)
    k.add_argument("--prev", required=True)
    k.add_argument("--approval", default="", help="批准文件；破坏性变更时校验")
    k.add_argument("--author", default="", help="变更作者，禁止其自批")
    k.add_argument("--reviewers-required", type=int, default=1, help="需要的有效批准人数")
    k.add_argument("--allow-reviewer", action="append", default=[],
                   help="批准人白名单，可多次；给了则只认名单内的人")
    k.set_defaults(fn=cmd_check)

    apv = sub.add_parser("approve", help="为破坏性变更签字（可多人追加）")
    apv.add_argument("--prev", required=True, help="基线规格")
    apv.add_argument("--spec", required=True, help="新规格")
    apv.add_argument("--reviewer", required=True, help="批准人姓名")
    apv.add_argument("--author", default="", help="变更作者（禁止其自批）")
    apv.add_argument("--comment", default="", help="批准理由")
    apv.add_argument("--date", default="", help="签字日期（显式传入以保证确定性）")
    apv.add_argument("--out", required=True, help="批准文件输出路径")
    apv.add_argument("--append", action="store_true", help="向已有批准文件追加签字")
    apv.add_argument("--reviewers-required", type=int, default=1, help="需要的有效批准人数")
    apv.set_defaults(fn=cmd_approve)

    s = sub.add_parser("snapshot", help="编译并封成可复现胶囊")
    s.add_argument("--spec", required=True)
    s.add_argument("--out", required=True, help="编译产物目录")
    s.add_argument("--capsule", required=True)
    s.add_argument("--prev", default="")
    s.add_argument("--date", default="")
    s.add_argument("--lang", action="append", default=[],
                   help="额外 SDK 语言：typescript/ts/go；可多次")
    s.add_argument("--no-python", action="store_true", help="不生成 Python SDK（默认生成）")
    s.add_argument("--root", default="", help="源码仓库根（默认当前目录）")
    s.set_defaults(fn=cmd_snapshot)

    v = sub.add_parser("verify", help="验证胶囊完整性与判据漂移")
    v.add_argument("capsule")
    v.add_argument("--root", default="")
    v.add_argument("--anchors", action="store_true")
    v.add_argument("--env", action="store_true")
    v.set_defaults(fn=cmd_verify)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
