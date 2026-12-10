"""OneFact 规格内核：单一事实源的加载、校验、规范化。

规格是一份 JSON，描述 API 的 types（数据模型）与 endpoints（端点）。
它是唯一事实源：SDK、契约测试、CHANGELOG 都从它同源编译，谁也不能手改产物。

为什么不用 OpenAPI
------------------
OpenAPI 很全，但目标是描述 HTTP 细节；OneFact 的目标是把「契约」当代码编译，
需要的是一份能稳定 diff、能判破坏性变更的最小 IR。JSON + 固定字段更好哈希、
更好做门禁，也就更好封进胶囊。真实项目可写适配层把 OpenAPI 转成 OneFact 规格。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

SPEC_VERSION = "1.0"

# 允许的基本类型；复杂类型用 dict/list + 已声明的 type 名
SCALARS = {"str", "int", "float", "bool", "bytes", "any"}
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}
_PARAM_IN = {"path", "query", "header", "body"}
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SpecError(ValueError):
    """规格不合法：拒绝编译，不产出半吊子代码。"""


def _check_name(s: str, where: str) -> None:
    if not isinstance(s, str) or not _NAME.match(s):
        raise SpecError(f"{where} 不是合法标识符：{s!r}")


def _semver(s: str) -> tuple[int, int, int]:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)$", s)
    if not m:
        raise SpecError(f"version 必须是 x.y.z：{s!r}")
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]


def _check_type(t: Any, types: set[str], where: str) -> None:
    if not isinstance(t, str):
        raise SpecError(f"{where} 的 type 必须是字符串：{t!r}")
    base = re.sub(r"^list\[|\]$", "", t) if t.startswith("list[") else t
    core = base[:-1] if base.endswith("]") else base
    if core in SCALARS or core in types:
        return
    raise SpecError(f"{where} 引用了未声明的类型：{t!r}")


def load_spec(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise SpecError(f"规格文件不存在：{p}")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SpecError(f"规格不是合法 JSON：{e}") from e
    return normalize(raw, source=str(p))


def normalize(raw: Any, *, source: str = "<memory>") -> dict[str, Any]:
    """校验并补全默认值；返回规范化规格（canonical）。不合法就抛 SpecError。"""
    if not isinstance(raw, dict):
        raise SpecError("规格根节点必须是对象")

    api = raw.get("api")
    _check_name(api, "api")
    version = raw.get("version")
    if not isinstance(version, str):
        raise SpecError("version 缺失或不是字符串")
    _semver(version)
    base_url = raw.get("baseUrl", "")
    if not isinstance(base_url, str):
        raise SpecError("baseUrl 必须是字符串")

    types_raw = raw.get("types", {})
    if not isinstance(types_raw, dict):
        raise SpecError("types 必须是对象")
    types: dict[str, dict[str, dict[str, Any]]] = {}
    for tname, fields in types_raw.items():
        _check_name(tname, f"types.{tname}")
        if not isinstance(fields, dict) or not fields:
            raise SpecError(f"types.{tname} 必须是非空对象")
        norm_fields: dict[str, dict[str, Any]] = {}
        for fname, meta in fields.items():
            _check_name(fname, f"types.{tname}.{fname}")
            if not isinstance(meta, dict):
                raise SpecError(f"types.{tname}.{fname} 必须是对象")
            norm_fields[fname] = {
                "type": meta.get("type", "any"),
                "required": bool(meta.get("required", False)),
                "doc": str(meta.get("doc", "")),
            }
        types[tname] = norm_fields

    declared = set(types)
    for tname, fields in types.items():
        for fname, meta in fields.items():
            _check_type(meta["type"], declared, f"types.{tname}.{fname}")

    endpoints_raw = raw.get("endpoints", [])
    if not isinstance(endpoints_raw, list):
        raise SpecError("endpoints 必须是数组")
    endpoints: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ep in endpoints_raw:
        if not isinstance(ep, dict):
            raise SpecError("endpoint 必须是对象")
        name = ep.get("name")
        _check_name(name, "endpoint.name")
        if name in seen:
            raise SpecError(f"endpoint 重名：{name}")
        seen.add(name)
        method = str(ep.get("method", "GET")).upper()
        if method not in METHODS:
            raise SpecError(f"endpoint {name} 的 method 不合法：{method}")
        path = ep.get("path")
        if not isinstance(path, str) or not path.startswith("/"):
            raise SpecError(f"endpoint {name} 的 path 必须以 / 开头")
        params: list[dict[str, Any]] = []
        for pr in ep.get("params", []):
            if not isinstance(pr, dict):
                raise SpecError(f"endpoint {name} 的 param 必须是对象")
            pname = pr.get("name")
            _check_name(pname, f"{name}.param")
            where = pr.get("in", "query")
            if where not in _PARAM_IN:
                raise SpecError(f"{name}.{pname} 的 in 不合法：{where}")
            params.append({
                "name": pname, "in": where,
                "type": pr.get("type", "str"),
                "required": bool(pr.get("required", True)),
                "doc": str(pr.get("doc", "")),
            })
        returns = ep.get("returns", "")
        if returns and not isinstance(returns, str):
            raise SpecError(f"endpoint {name} 的 returns 必须是字符串")
        errors = ep.get("errors", [])
        if not isinstance(errors, list):
            raise SpecError(f"endpoint {name} 的 errors 必须是数组")
        endpoints.append({
            "name": name, "method": method, "path": path,
            "params": params, "returns": returns,
            "errors": [int(e) for e in errors],
            "doc": str(ep.get("doc", "")),
        })

    canonical: dict[str, Any] = {
        "schema": SPEC_VERSION,
        "source": Path(source).name,
        "api": api,
        "version": version,
        "baseUrl": base_url,
        "types": {k: types[k] for k in sorted(types)},
        "endpoints": sorted(endpoints, key=lambda e: e["name"]),
    }
    # 类型引用校验（endpoints 的 params / returns）
    for ep in canonical["endpoints"]:
        for pr in ep["params"]:
            _check_type(pr["type"], declared, f"{ep['name']}.{pr['name']}")
        if ep["returns"]:
            _check_type(ep["returns"], declared, f"{ep['name']}.returns")
    return canonical


def spec_hash(spec: dict[str, Any]) -> str:
    """稳定哈希：`source` 是路径元数据，不进哈希（换目录不改变契约身份）。"""
    payload = {k: v for k, v in spec.items() if k != "source"}
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def semver(spec: dict[str, Any]) -> tuple[int, int, int]:
    return _semver(spec["version"])
