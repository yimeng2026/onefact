"""破坏性变更批准流程：让 major 版本升级有「第二个人签字」的可证伪证据。

为什么需要
----------
semver 门禁只能证明「版本号撒没撒谎」，证明不了「这次破坏是不是有人同意过」。
一个人可以自己删端点、自己把版本改成 2.0.0、自己放行。批准流程补上这一环：
破坏性变更除了升 major，还必须拿到指定人数的、非作者的、互不相同的 reviewer 签字。

四道可证伪判据（任一不满足即 ok=False）
---------------------------------------
1. 内容绑定：批准记录 baseHash/headHash（规格稳定哈希），规格改一个字节即作废。
2. 清单绑定：批准记录 breakingFingerprint（本次破坏性变更集合的稳定指纹），
   追加/替换破坏性变更即作废——防止「批准时删 1 个端点、提交时删 3 个」。
3. 禁止自批：author（变更作者）不得出现在批准人里。
4. 人数与身份门槛：至少 reviewers_required 个互不相同的批准人；若调用方给了
   allowed_reviewers 白名单，批准人必须都在名单里。

关于「签名」的诚实边界
----------------------
每条批准的 signature 是 sha256(承诺) 的**完整性校验**，能发现文件被意外改动，
但不是密码学签名——任何人都能重算。真正的防伪造靠两点：批准文件进版本库（由
commit 身份背书），以及 CI 用 allowed_reviewers 限制谁有权签（读 CODEOWNERS/配置）。
本模块不假装自己做了密钥管理。零外部依赖、纯函数，本地与 CI 判定完全一致。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from . import diff as D
from . import spec as S

APPROVAL_SCHEMA = "onefact-approval-1"


class ApprovalError(ValueError):
    """批准记录不合法或判据不满足。"""


def breaking_fingerprint(changes: list[dict[str, str]]) -> str:
    """破坏性变更集合的稳定指纹：与顺序无关，只认「哪些破坏」。"""
    items = sorted(
        (c["kind"], c["target"]) for c in changes if c.get("level") == D.BREAKING
    )
    blob = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _commitment(reviewer: str, date: str, comment: str, fingerprint: str) -> str:
    payload = [reviewer, date, comment, fingerprint]
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def create_approval(base: dict[str, Any], head: dict[str, Any], *,
                    reviewer: str, comment: str = "", date: str = "",
                    author: str = "", existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """创建或追加批准记录。

    - reviewer 不能为空、不能等于 author、不能与已有批准人重复。
    - 若给 existing，必须与本次的规格/破坏清单绑定一致，否则拒绝追加
      （防止把旧批准的签字挪到一份不同的规格上）。
    """
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise ApprovalError("批准人不能为空")
    if author and reviewer == author.strip():
        raise ApprovalError(f"禁止自批：批准人 {reviewer!r} 就是变更作者")

    d = D.diff_specs(base, head)
    fp = breaking_fingerprint(d["changes"])
    base_hash, head_hash = S.spec_hash(base), S.spec_hash(head)

    if existing is None:
        approval: dict[str, Any] = {
            "schema": APPROVAL_SCHEMA,
            "api": head["api"],
            "fromVersion": base["version"],
            "toVersion": head["version"],
            "baseHash": base_hash,
            "headHash": head_hash,
            "breakingFingerprint": fp,
            "breakingTargets": sorted(
                c["target"] for c in d["changes"] if c.get("level") == D.BREAKING
            ),
            "approvals": [],
        }
    else:
        approval = json.loads(json.dumps(existing))  # 深拷贝，不改调用方对象
        if approval.get("baseHash") != base_hash or approval.get("headHash") != head_hash:
            raise ApprovalError("已有批准绑定的规格版本与本次不一致，不能追加签字")
        if approval.get("breakingFingerprint") != fp:
            raise ApprovalError("已有批准绑定的破坏性变更清单与本次不一致，不能追加签字")

    names = [a.get("reviewer", "") for a in approval["approvals"]]
    if reviewer in names:
        raise ApprovalError(f"批准人 {reviewer!r} 已签过字，不能重复")
    approval["approvals"].append({
        "reviewer": reviewer,
        "date": date,
        "comment": comment,
        "signature": _commitment(reviewer, date, comment, fp),
    })
    approval["approvals"].sort(key=lambda a: a["reviewer"])  # 确定性：与签字顺序无关
    return approval


def verify_approval(approval: dict[str, Any], base: dict[str, Any], head: dict[str, Any], *,
                    author: str = "", reviewers_required: int = 1,
                    allowed_reviewers: list[str] | None = None) -> dict[str, Any]:
    """校验批准是否满足全部判据。纯函数，返回结构化结论，不抛异常。"""
    reasons: list[str] = []

    if approval.get("schema") != APPROVAL_SCHEMA:
        reasons.append(f"批准记录 schema 不匹配（期望 {APPROVAL_SCHEMA}）")

    d = D.diff_specs(base, head)
    fp = breaking_fingerprint(d["changes"])
    base_hash, head_hash = S.spec_hash(base), S.spec_hash(head)
    if approval.get("baseHash") != base_hash:
        reasons.append("基线规格哈希不匹配：批准针对的是另一份基线")
    if approval.get("headHash") != head_hash:
        reasons.append("新规格哈希不匹配：规格在批准后又被改动，签字作废")
    if approval.get("breakingFingerprint") != fp:
        reasons.append("破坏性变更清单指纹不匹配：实际破坏与批准时的不一致")

    entries = approval.get("approvals", [])
    if not isinstance(entries, list):
        reasons.append("approvals 不是数组")
        entries = []
    valid_names: list[str] = []
    allowed = set(allowed_reviewers) if allowed_reviewers is not None else None
    for e in entries:
        if not isinstance(e, dict):
            reasons.append("存在非法批准条目")
            continue
        name = str(e.get("reviewer", "")).strip()
        if not name:
            reasons.append("存在空批准人")
            continue
        expect = _commitment(name, str(e.get("date", "")), str(e.get("comment", "")), fp)
        if e.get("signature") != expect:
            reasons.append(f"批准人 {name} 的签名校验失败：记录被改动或清单已变")
            continue
        if author and name == author.strip():
            reasons.append(f"禁止自批：批准人 {name} 就是变更作者")
            continue
        if allowed is not None and name not in allowed:
            reasons.append(f"批准人 {name} 不在允许名单里")
            continue
        valid_names.append(name)

    unique = set(valid_names)
    if len(unique) != len(valid_names):
        reasons.append("同一批准人重复签字不计数")
        valid_names = sorted(unique)
    if len(set(valid_names)) < reviewers_required:
        reasons.append(f"有效批准人不足：需要 {reviewers_required} 名，实际 {len(set(valid_names))} 名")

    breaking = [c for c in d["changes"] if c.get("level") == D.BREAKING]
    return {
        "ok": not reasons,
        "reasons": reasons,
        "reviewersRequired": reviewers_required,
        "validReviewers": sorted(set(valid_names)),
        "validCount": len(set(valid_names)),
        "breakingCount": len(breaking),
        "fingerprint": fp,
        "summary": (
            f"批准校验通过：{len(set(valid_names))} 名有效批准人，覆盖 {len(breaking)} 项破坏性变更"
            if not reasons else "批准校验未通过：" + "；".join(reasons)
        ),
    }


def load_approval(path: str) -> dict[str, Any]:
    p = str(path)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError as e:
        raise ApprovalError(f"批准文件不存在：{p}") from e
    except json.JSONDecodeError as e:
        raise ApprovalError(f"批准文件不是合法 JSON：{e}") from e
    if not isinstance(data, dict):
        raise ApprovalError("批准文件根节点必须是对象")
    return data


def save_approval(approval: dict[str, Any], path: str) -> None:
    from pathlib import Path
    p = Path(path)
    if p.parent and str(p.parent) not in ("", "."):
        p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(approval, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
