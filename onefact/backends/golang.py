"""Go SDK 后端：一份规格 → model.go + client.go，零第三方依赖（net/http）。

类型映射：
  str/bytes → string   int → int   float → float64   bool → bool
  any → any            list[T] → []T   model → 对应 struct（首字母大写）
必填字段无 omitempty，可选字段带 omitempty + 指针（区分零值与缺省）。
端点方法签名与规格一一对应。
"""

from __future__ import annotations

import re
from typing import Any

from ..spec import spec_hash

_HDR = "// 由 OneFact 从规格同源编译，请勿手改。改规格后重新 compile。\n"


def go_type(t: str) -> str:
    if t.startswith("list[") and t.endswith("]"):
        return "[]" + go_type(t[5:-1])
    return {
        "str": "string", "bytes": "string", "int": "int", "float": "float64",
        "bool": "bool", "any": "any",
    }.get(t, exported(t))


def exported(s: str) -> str:
    """Go 可见性：首字母大写；非法字符转下划线。"""
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    if not s:
        return "X"
    return s[0].upper() + s[1:]


def _quote(s: str) -> str:
    # Go 字符串字面量：JSON 字符串语法兼容（都用双引号 + 反斜杠转义）
    import json
    return json.dumps(s, ensure_ascii=False)


def _comment(doc: str, indent: str = "") -> str:
    return "".join(f"{indent}// {line}\n" for line in doc.splitlines() if line) if doc else ""


def compile_models(spec: dict[str, Any]) -> str:
    lines = [_HDR, "package " + re.sub(r"[^a-z0-9]", "", spec["api"].lower()) or "api", "",
             "// OneFact 数据模型（同源编译）", ""]
    lines[1] = "package " + (re.sub(r"[^a-z0-9]", "", spec["api"].lower()) or "api")
    lines += [
        f"const APIName = {_quote(spec['api'])}",
        f"const Version = {_quote(spec['version'])}",
        f"const BaseURL = {_quote(spec['baseUrl'])}",
        f"const SpecSHA256 = {_quote(spec_hash(spec))}",
        "",
    ]
    for name, fields in spec["types"].items():
        lines.append(_comment(f"{name} 由规格编译。", ""))
        lines.append(f"type {exported(name)} struct {{")
        for fname, meta in sorted(fields.items(), key=lambda kv: (not kv[1]["required"], kv[0])):
            t = go_type(meta["type"])
            tag = f'`json:"{fname}"`' if meta["required"] else f'`json:"{fname},omitempty"`'
            field = exported(fname)
            if not meta["required"] and t not in ("[]" + t[2:],):
                # 可选字段用指针区分零值与缺省；slice/map 本身可为 nil，不必再取指针
                if not t.startswith("[]"):
                    t = "*" + t
            lines.append(f"    {field} {t} {tag}")
            if meta["doc"]:
                lines[-1] += " // " + meta["doc"].replace("\n", " ")
        if not fields:
            lines.append("    // 空类型")
        lines += ["}", ""]
    return "\n".join(lines).rstrip() + "\n"


def compile_client(spec: dict[str, Any]) -> str:
    pkg = re.sub(r"[^a-z0-9]", "", spec["api"].lower()) or "api"
    lines = [
        _HDR,
        f"package {pkg}",
        "",
        "// OneFact Go 客户端（同源编译，零第三方依赖）",
        "import (",
        '    "bytes"',
        '    "encoding/json"',
        '    "fmt"',
        '    "net/http"',
        '    "net/url"',
        '    "strings"',
        '    "time"',
        ")",
        "",
        "type ApiError struct {",
        "    Status int",
        "    Body   string",
        "}",
        "",
        "func (e *ApiError) Error() string {",
        "    return fmt.Sprintf(\"HTTP %d: %s\", e.Status, e.Body)",
        "}",
        "",
        "type Client struct {",
        "    BaseURL string",
        "    HTTP    *http.Client",
        "}",
        "",
        "func NewClient() *Client {",
        "    return &Client{BaseURL: strings.TrimRight(BaseURL, \"/\"), HTTP: &http.Client{Timeout: 10 * time.Second}}",
        "}",
        "",
        "func (c *Client) call(method, path string, query url.Values, body any) ([]byte, error) {",
        "    full := c.BaseURL + path",
        "    if len(query) > 0 {",
        "        full += \"?\" + query.Encode()",
        "    }",
        "    var reader *bytes.Reader",
        "    if body != nil {",
        "        data, err := json.Marshal(body)",
        "        if err != nil { return nil, err }",
        "        reader = bytes.NewReader(data)",
        "    } else {",
        "        reader = bytes.NewReader(nil)",
        "    }",
        "    req, err := http.NewRequest(method, full, reader)",
        "    if err != nil { return nil, err }",
        "    if body != nil { req.Header.Set(\"Content-Type\", \"application/json\") }",
        "    resp, err := c.HTTP.Do(req)",
        "    if err != nil { return nil, err }",
        "    defer resp.Body.Close()",
        "    var buf bytes.Buffer",
        "    if _, err := buf.ReadFrom(resp.Body); err != nil { return nil, err }",
        "    if resp.StatusCode < 200 || resp.StatusCode >= 300 {",
        "        return nil, &ApiError{Status: resp.StatusCode, Body: buf.String()}",
        "    }",
        "    return buf.Bytes(), nil",
        "}",
        "",
        "func str(v any) string { return fmt.Sprint(v) }",
        "",
    ]
    for ep in spec["endpoints"]:
        params = ep["params"]
        args = ", ".join(f"{p['name']} {go_type(p['type'])}" for p in params)
        ret = go_type(ep["returns"]) if ep["returns"] else "any"
        lines.append(_comment(f"{ep['name']} {ep['method']} {ep['path']}。{ep['doc']}", ""))
        lines.append(f"func (c *Client) {exported(ep['name'])}({args}) ({ret}, error) {{")
        lines.append(f"    path := {_quote(ep['path'])}")
        for p in params:
            if p["in"] == "path":
                pn = p["name"]
                lines.append(f"    path = strings.ReplaceAll(path, \"{{{pn}}}\", url.PathEscape(str({pn})))")
        lines.append("    query := url.Values{}")
        for p in params:
            if p["in"] == "query":
                pn = p["name"]
                lines.append(f'    query.Set("{pn}", str({pn}))')
        b_params = [p["name"] for p in params if p["in"] == "body"]
        if b_params:
            if len(b_params) == 1:
                body_expr = b_params[0]
            else:
                fields = ", ".join(f'"{n}": {n}' for n in b_params)
                body_expr = f"map[string]any{{{fields}}}"
        else:
            body_expr = "nil"
        # 无返回类型的端点不消费 data，用 _ 避免 declared-and-not-used 编译错误
        data_var = "data" if ep["returns"] else "_"
        lines.append(f"    {data_var}, err := c.call(\"{ep['method']}\", path, query, {body_expr})")
        lines.append("    if err != nil {")
        lines.append(f"        var zero {ret}")
        lines.append("        return zero, err")
        lines.append("    }")
        if ep["returns"]:
            lines.append(f"    var out {ret}")
            lines.append("    if err := json.Unmarshal(data, &out); err != nil {")
            lines.append(f"        var zero {ret}")
            lines.append("        return zero, err")
            lines.append("    }")
            lines.append("    return out, nil")
        else:
            lines.append("    return nil, nil")
        lines += ["}", ""]
    return "\n".join(lines).rstrip() + "\n"


def compile(spec: dict[str, Any]) -> dict[str, str]:
    pkg = re.sub(r"[^a-z0-9]", "", spec["api"].lower()) or "api"
    return {"model.go": compile_models(spec), "client.go": compile_client(spec)}
