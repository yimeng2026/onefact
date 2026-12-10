"""OpenAPI 3.x → OneFact 规格适配层（零外部依赖，只吃 JSON）。

为什么只吃 JSON
---------------
YAML 需要 PyYAML；OneFact 坚持零依赖，所以接收 OpenAPI 的 JSON 形式
（OpenAPI 规范本身要求 JSON/YAML 等价，转换成 JSON 不丢语义）。
若手上是 YAML，用任何 yaml→json 工具转一下再喂进来，适配层不碰解析。

有损报告
--------
OneFact 是最小 IR，OpenAPI 的丰富语义装不下。适配层把所有「被丢弃或降级」
的东西记进 losses，绝不静默丢弃：
  - oneOf/anyOf → 降为 any；allOf 只取首个成员
  - 内联 object / 约束（minLength、enum…） → 丢弃或降级
  - 无 operationId 的端点 → 用 method+path 生成名字
这样采用前就能看清会损失什么，而不是被悄悄吞掉。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .. import spec as S

_PATH_PARAM = {"path", "query", "header", "cookie"}


class AdapterError(ValueError):
    pass


def re_safe(s: str) -> str:
    """把路径/title 变成合法 Python 标识符。"""
    ident = "".join(c if c.isalnum() else "_" for c in str(s))
    if ident and ident[0].isdigit():
        ident = "_" + ident
    return ident or "api"


def _note(losses: list[str], msg: str) -> None:
    if msg not in losses:
        losses.append(msg)


def _resolve(schema: Any, *, losses: list[str], where: str) -> str:
    """把一个 OpenAPI schema 解析成 OneFact 类型字符串。"""
    if not isinstance(schema, dict):
        return "any"
    if "$ref" in schema:
        ref = str(schema["$ref"])
        m = re.match(r"^#/components/schemas/(.+)$", ref)
        if not m:
            _note(losses, f"{where}: 暂不支持的 $ref {ref!r}，降为 any")
            return "any"
        return m.group(1).split("/")[0]
    if "allOf" in schema:
        parts = schema["allOf"]
        if len(parts) > 1:
            _note(losses, f"{where}: allOf 多成员只取首个，其余组合语义丢弃")
        return _resolve(parts[0], losses=losses, where=where) if parts else "any"
    if "oneOf" in schema or "anyOf" in schema:
        _note(losses, f"{where}: oneOf/anyOf 降为 any")
        return "any"
    t = schema.get("type", "any")
    if t == "array":
        inner = _resolve(schema.get("items", {}), losses=losses, where=where)
        return f"list[{inner}]"
    if t == "integer":
        return "int"
    if t == "number":
        return "float"
    if t == "boolean":
        return "bool"
    if t == "string":
        return "bytes" if schema.get("format") == "binary" else "str"
    if t == "object":
        _note(losses, f"{where}: 内联 object 降为 any（建议抽成 named schema）")
        return "any"
    return "any"


def _param(p: dict, *, losses: list[str], ep_name: str) -> dict:
    where = str(p.get("in", "query"))
    if where == "cookie":
        _note(losses, f"{ep_name}: cookie 参数 {p.get('name')!r} 降为 query")
        where = "query"
    return {
        "name": p["name"],
        "in": where if where in {"path", "query", "header"} else "query",
        "type": _resolve(p.get("schema", {}), losses=losses, where=f"{ep_name}.{p.get('name')}"),
        "required": bool(p.get("required", where == "path")),
        "doc": str(p.get("description", "")),
    }


def adapt_openapi(doc: dict, *, api_name: str = "", version: str = "",
                  source: str = "openapi.json") -> tuple[dict, list[str]]:
    """把 OpenAPI 3.x JSON 转成 OneFact 规格。返回 (规范化规格, 保真度提示列表)。

    转换是有损的：约束（minLength、enum、oneOf…）OneFact IR 不表达，
    这些差异列在返回的 lossy notes 里，绝不假装无损。
    """
    if not isinstance(doc, dict):
        raise AdapterError("OpenAPI 文档根节点必须是对象")
    ver = str(doc.get("openapi", ""))
    if not ver.startswith("3."):
        raise AdapterError(f"只支持 OpenAPI 3.x，实际：{ver!r}")

    losses: list[str] = []
    schemas = doc.get("components", {}).get("schemas", {})

    # ---- types ----
    types: dict[str, dict] = {}
    for name, sch in schemas.items():
        if not isinstance(sch, dict):
            continue
        if "oneOf" in sch or "anyOf" in sch:
            _note(losses, f"types.{name}: oneOf/anyOf 降为 any")
        for key in ("minLength", "maxLength", "enum", "pattern", "minimum", "maximum"):
            if key in str(sch):
                _note(losses, f"types.{name}: 约束 {key} 不在 OneFact IR 中，丢弃")
                break
        props = sch.get("properties", {})
        required = set(sch.get("required", []))
        fields: dict[str, dict] = {}
        for fname, fsch in props.items():
            fields[fname] = {
                "type": _resolve(fsch, losses=losses, where=f"types.{name}.{fname}"),
                "required": fname in required,
                "doc": str(fsch.get("description", "")) if isinstance(fsch, dict) else "",
            }
        types[re_safe(name)] = fields or {"value": {"type": "any", "required": True, "doc": ""}}

    # ---- endpoints ----
    endpoints: list[dict] = []
    for path, methods in (doc.get("paths", {}) or {}).items():
        if not isinstance(methods, dict):
            continue
        for method, op in methods.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head"}:
                continue
            if not isinstance(op, dict):
                continue
            name = re_safe(str(op.get("operationId", "")).strip() or method + "_" + path)
            params = [_param(p, losses=losses, ep_name=name) for p in op.get("parameters", [])]

            rb = op.get("requestBody", {})
            if rb:
                content = rb.get("content", {}) or {}
                sch = (content.get("application/json", {}) or {}).get("schema", {})
                if "$ref" in sch:
                    tname = re_safe(_resolve(sch, losses=losses, where=f"{name}.requestBody"))
                    for fname, meta in types.get(tname, {}).items():
                        params.append({"name": fname, "in": "body", "type": meta["type"],
                                       "required": meta["required"], "doc": meta["doc"]})
                    _note(losses, f"{name}: requestBody $ref {tname} 展开为 body 字段")

            returns = ""
            responses = op.get("responses", {}) or {}
            for code in ("200", "201", "2XX", "default"):
                if code not in responses:
                    continue
                content = (responses[code] or {}).get("content", {}) or {}
                sch = (content.get("application/json", {}) or {}).get("schema", {})
                if sch:
                    returns = _resolve(sch, losses=losses, where=f"{name}.response")
                break
            endpoints.append({
                "name": name, "method": method.upper(), "path": path,
                "params": params, "returns": returns,
                "errors": sorted(int(c) for c in responses
                                 if str(c).isdigit() and int(c) >= 400),
                "doc": str(op.get("summary", op.get("description", ""))),
            })

    info = doc.get("info", {}) or {}
    out_api = api_name or re_safe(str(info.get("title", "Api")))
    out_ver = version or str(info.get("version", "0.1.0"))
    servers = doc.get("servers", []) or []
    base_url = str(servers[0].get("url", "")) if servers and isinstance(servers[0], dict) else ""
    raw = {"api": out_api, "version": out_ver, "baseUrl": base_url,
           "types": types, "endpoints": endpoints}

    # 适配层允许非 x.y.z 的 OpenAPI 版本：统一补为 x.y.0
    if not re.match(r"^\d+\.\d+\.\d+$", out_ver):
        m = re.match(r"^(\d+\.\d+)", out_ver)
        out_ver = (m.group(1) + ".0") if m else "0.1.0"
        raw["version"] = out_ver
        _note(losses, f"版本 {info.get('version')!r} 归一化为 {out_ver}")

    return S.normalize(raw, source=source), losses


def load_openapi(path: str | Path, **kw: Any) -> tuple[dict, list[str]]:
    p = Path(path)
    if not p.is_file():
        raise AdapterError(f"OpenAPI 文件不存在：{p}")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise AdapterError(f"OpenAPI 不是合法 JSON：{e}（YAML 需先转 JSON）") from e
    return adapt_openapi(doc, **kw)
