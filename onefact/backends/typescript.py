"""TypeScript SDK 后端：一份规格 → types.ts + client.ts，零第三方依赖（fetch）。

生成的 .ts 用标准 TS 语法，类型映射：
  str/bytes → string   int/float → number   bool → boolean   any → unknown
  list[T] → T[]        model → 对应 interface
必填字段无 ?，可选字段带 ?；端点方法签名与规格一一对应，便于契约测试比对。
"""

from __future__ import annotations

import json
from typing import Any

from ..spec import spec_hash


def ts_str(s: str) -> str:
    """生成合法的 TS 字符串字面量（JSON 字符串语法是 TS 的子集）。"""
    return json.dumps(s, ensure_ascii=False)

_HDR = "// 由 OneFact 从规格同源编译，请勿手改。改规格后重新 compile。\n"


def ts_type(t: str) -> str:
    if t.startswith("list[") and t.endswith("]"):
        return ts_type(t[5:-1]) + "[]"
    return {
        "str": "string", "bytes": "string", "int": "number", "float": "number",
        "bool": "boolean", "any": "unknown",
    }.get(t, t)


def _safe_doc(doc: str) -> str:
    return doc.replace("*/", "* /").replace("\n", " ")


def compile_types(spec: dict[str, Any]) -> str:
    lines = [_HDR, "// OneFact 数据模型（同源编译）", ""]
    for name, fields in spec["types"].items():
        lines.append(f"export interface {name} {{")
        for fname, meta in sorted(fields.items(), key=lambda kv: (not kv[1]["required"], kv[0])):
            q = "" if meta["required"] else "?"
            t = ts_type(meta["type"])
            doc = f"  /** {_safe_doc(meta['doc'])} */\n" if meta["doc"] else ""
            lines.append(f"{doc}  {fname}{q}: {t};")
        if not fields:
            lines.append("  [key: string]: unknown;")
        lines += ["}", ""]
    lines += [
        f"export const API_NAME = {ts_str(spec['api'])};",
        f"export const VERSION = {ts_str(spec['version'])};",
        f"export const BASE_URL = {ts_str(spec['baseUrl'])};",
        f"export const SPEC_SHA256 = {ts_str(spec_hash(spec))};",
        "",
    ]
    return "\n".join(lines).rstrip() + "\n"


def compile_client(spec: dict[str, Any]) -> str:
    lines = [
        _HDR,
        "// OneFact TypeScript 客户端（同源编译，零第三方依赖）",
        'import { BASE_URL, SPEC_SHA256, VERSION } from "./types";',
        'import type {',
    ]
    models = sorted(spec["types"])
    for i, name in enumerate(models):
        comma = "," if i < len(models) - 1 else ""
        lines.append(f"  {name}{comma}")
    if not models:
        lines[-1] = "  // 无命名类型"
    lines += [
        "",
        "export class ApiError extends Error {",
        "  constructor(public status: number, public body: string) {",
        "    super(`HTTP ${status}: ${body.slice(0, 200)}`);",
        "  }",
        "}",
        "",
        "export class Client {",
        "  constructor(public baseUrl: string = BASE_URL, public timeoutMs = 10000) {}",
        "",
        "  private async call(method: string, path: string, opts: {",
        "    query?: Record<string, unknown>; body?: unknown",
        "  } = {}): Promise<unknown> {",
        "    let url = this.baseUrl.replace(/\\/$/, '') + path;",
        "    if (opts.query) {",
        "      const q = new URLSearchParams();",
        "      for (const [k, v] of Object.entries(opts.query)) {",
        "        if (v !== undefined && v !== null) q.append(k, String(v));",
        "      }",
        "      const qs = q.toString();",
        "      if (qs) url += '?' + qs;",
        "    }",
        "    const resp = await fetch(url, {",
        "      method,",
        "      headers: opts.body !== undefined ? { 'Content-Type': 'application/json' } : undefined,",
        "      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,",
        "    });",
        "    const text = await resp.text();",
        "    if (!resp.ok) throw new ApiError(resp.status, text);",
        "    return text ? JSON.parse(text) : undefined;",
        "  }",
        "",
    ]
    for ep in spec["endpoints"]:
        params = ep["params"]
        args = []
        for p in params:
            q = "" if p["required"] else "?"
            args.append(f"{p['name']}{q}: {ts_type(p['type'])}")
        ret = ts_type(ep["returns"]) if ep["returns"] else "unknown"
        doc = f"  /** {_safe_doc(ep['doc'] or ep['method'] + ' ' + ep['path'])} */\n" if (
            ep["doc"] or ep["method"]) else ""
        lines.append(f"{doc}  async {ep['name']}({', '.join(args)}): Promise<{ret}> {{")
        # 先定义 path，再做路径参数替换（顺序不能反）
        lines.append(f'    let path = "{ep["path"]}";')
        for p in params:
            if p["in"] == "path":
                pn = p["name"]
                lines.append(
                    f'    path = path.replace("{{{pn}}}", encodeURIComponent(String({pn})));')
        q_params = [p["name"] for p in params if p["in"] == "query"]
        b_params = [p["name"] for p in params if p["in"] == "body"]
        if q_params:
            qs = ", ".join(f"{n}: {n}" for n in q_params)
            opt = f"{{ query: {{ {qs} }} }}"
        elif b_params:
            if len(b_params) == 1:
                opt = f"{{ body: {b_params[0]} }}"
            else:
                inner = ", ".join(b_params)
                opt = f"{{ body: {{ {inner} }} }}"
        else:
            opt = "undefined"
        lines.append(f'    return (await this.call("{ep["method"]}", path, {opt})) as {ret};')
        lines += ["  }", ""]
    lines += ["}", ""]
    return "\n".join(lines).rstrip() + "\n"


def compile(spec: dict[str, Any]) -> dict[str, str]:
    return {"types.ts": compile_types(spec), "client.ts": compile_client(spec)}
