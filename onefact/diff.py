"""规格 diff 与 semver 门禁：契约改一行，自动判定该升大版本还是小版本。

破坏性变更（要求 major）：
  端点删除、方法/路径改变、参数删除、参数类型改变、必填被新增、类型字段删除/改型。
向下兼容新增（要求 minor）：
  新端点、新可选参数、新类型、类型新增可选字段。
仅修订（patch）：
  doc 变化、errors 列表变化、baseUrl 变化。

门禁不是建议，是判据：声明的版本号若低于 diff 要求的最低档，直接 fail。
这样 changelog 里的「1.2.0 → 2.0.0 破坏性」不会是嘴上说说。
"""

from __future__ import annotations

from typing import Any

from .spec import semver

BREAKING = "breaking"
MINOR = "minor"
PATCH = "patch"
NONE = "none"
_RANK = {NONE: 0, PATCH: 1, MINOR: 2, BREAKING: 3}


def _ep_map(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["name"]: e for e in spec.get("endpoints", [])}


def _param_map(ep: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in ep.get("params", [])}


def diff_specs(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """返回结构化差异，每项带 level（breaking/minor/patch）。"""
    changes: list[dict[str, str]] = []

    def add(level: str, kind: str, target: str, detail: str) -> None:
        changes.append({"level": level, "kind": kind, "target": target, "detail": detail})

    # ---- baseUrl / doc 属修订 ----
    if old.get("baseUrl") != new.get("baseUrl"):
        add(PATCH, "baseUrl", "baseUrl", f"{old.get('baseUrl')!r} → {new.get('baseUrl')!r}")

    # ---- types ----
    ot, nt = old.get("types", {}), new.get("types", {})
    for name in sorted(set(ot) - set(nt)):
        add(BREAKING, "type-removed", name, "类型被删除")
    for name in sorted(set(nt) - set(ot)):
        add(MINOR, "type-added", name, "新增类型")
    for name in sorted(set(ot) & set(nt)):
        of, nf = ot[name], nt[name]
        for f in sorted(set(of) - set(nf)):
            add(BREAKING, "field-removed", f"{name}.{f}", "字段被删除")
        for f in sorted(set(nf) - set(of)):
            level = BREAKING if nf[f].get("required") else MINOR
            add(level, "field-added", f"{name}.{f}",
                f"新增{'必填' if nf[f].get('required') else '可选'}字段")
        for f in sorted(set(of) & set(nf)):
            if of[f].get("type") != nf[f].get("type"):
                add(BREAKING, "field-type-changed", f"{name}.{f}",
                    f"{of[f]['type']} → {nf[f]['type']}")
            if not of[f].get("required") and nf[f].get("required"):
                add(BREAKING, "field-required-added", f"{name}.{f}", "可选字段变必填")
            if of[f].get("doc") != nf[f].get("doc"):
                add(PATCH, "field-doc", f"{name}.{f}", "字段说明变化")

    # ---- endpoints ----
    oe, ne = _ep_map(old), _ep_map(new)
    for name in sorted(set(oe) - set(ne)):
        add(BREAKING, "endpoint-removed", name, "端点被删除")
    for name in sorted(set(ne) - set(oe)):
        add(MINOR, "endpoint-added", name, f"新增 {ne[name]['method']} {ne[name]['path']}")
    for name in sorted(set(oe) & set(ne)):
        a, b = oe[name], ne[name]
        if a["method"] != b["method"]:
            add(BREAKING, "method-changed", name, f"{a['method']} → {b['method']}")
        if a["path"] != b["path"]:
            add(BREAKING, "path-changed", name, f"{a['path']} → {b['path']}")
        if a.get("returns") != b.get("returns"):
            add(BREAKING, "returns-changed", name, f"{a.get('returns')!r} → {b.get('returns')!r}")
        if set(a.get("errors", [])) != set(b.get("errors", [])):
            add(PATCH, "errors-changed", name, "错误码列表变化")
        if a.get("doc") != b.get("doc"):
            add(PATCH, "doc", name, "文档变化")
        op, np_ = _param_map(a), _param_map(b)
        for pn in sorted(set(op) - set(np_)):
            add(BREAKING, "param-removed", f"{name}.{pn}", "参数被删除")
        for pn in sorted(set(np_) - set(op)):
            level = BREAKING if np_[pn].get("required") else MINOR
            add(level, "param-added", f"{name}.{pn}",
                f"新增{'必填' if np_[pn].get('required') else '可选'}参数")
        for pn in sorted(set(op) & set(np_)):
            before, after = op[pn], np_[pn]
            for key, label in (("type", "类型"), ("in", "位置")):
                if before.get(key) != after.get(key):
                    add(BREAKING, f"param-{key}-changed", f"{name}.{pn}",
                        f"{label} {before.get(key)!r} → {after.get(key)!r}")
            if not before.get("required") and after.get("required"):
                add(BREAKING, "param-required-added", f"{name}.{pn}", "可选参数变必填")
            if before.get("doc") != after.get("doc"):
                add(PATCH, "param-doc", f"{name}.{pn}", "参数说明变化")

    required = _required_level(changes)
    return {
        "from": old.get("version", ""),
        "to": new.get("version", ""),
        "changes": changes,
        "requiredBump": required,
        "counts": {
            "breaking": sum(1 for c in changes if c["level"] == BREAKING),
            "minor": sum(1 for c in changes if c["level"] == MINOR),
            "patch": sum(1 if c["level"] == PATCH else 0 for c in changes),
        },
    }


def _required_level(changes: list[dict[str, str]]) -> str:
    levels = {c["level"] for c in changes}
    for level in (BREAKING, MINOR, PATCH):
        if level in levels:
            return level
    return NONE


def check_version(old: dict[str, Any], new: dict[str, Any],
                  diff: dict[str, Any] | None = None) -> dict[str, Any]:
    """门禁：声明版本是否诚实反映 diff 的破坏程度。"""
    d = diff if diff is not None else diff_specs(old, new)
    required = _required_level(d["changes"])
    ov, nv = semver(old), semver(new)
    actual = _bump_kind(ov, nv)
    ok = _RANK[actual] >= _RANK[required]
    return {
        "ok": ok,
        "required": required,
        "actual": actual,
        "from": ".".join(map(str, ov)),
        "to": ".".join(map(str, nv)),
        "message": ("门禁通过" if ok else
                    f"版本声明 {old['version']} → {new['version']} 不足以覆盖 {required} 变更"),
    }


def _bump_kind(old: tuple[int, int, int], new: tuple[int, int, int]) -> str:
    if new[0] > old[0]:
        return BREAKING
    if new[0] < old[0] or new[1] < old[1] or new[2] < old[2]:
        return BREAKING  # 版本回退一律当破坏性
    if new[1] > old[1]:
        return MINOR
    if new[2] > old[2]:
        return PATCH
    return NONE
