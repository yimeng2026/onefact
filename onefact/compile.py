"""同源编译器：一份规格 → SDK + 契约测试 + CHANGELOG，确定性字节输出。

确定性纪律
----------
1. 产物里不写当前时间、不写绝对路径、不写环境信息。CHANGELOG 的版本号来自规格，
   日期由调用方显式传入（不传就省略）——否则同一份规格今天编和明天编哈希不同，
   胶囊签名永远失败。
2. 所有输出按名字排序，字典键固定顺序。
3. SDK 不依赖第三方库：urllib + json + typing，拿到任何地方都能跑。
"""

from __future__ import annotations

from typing import Any

from .diff import diff_specs
from .spec import spec_hash

_HDR = "# 由 OneFact 从规格同源编译，请勿手改。改规格后重新 compile。\n"


def _py_type(t: str) -> str:
    core = t[5:-1] if t.startswith("list[") and t.endswith("]") else t
    mapping = {"str": "str", "int": "int", "float": "float", "bool": "bool",
               "bytes": "bytes", "any": "Any"}
    inner = mapping.get(core, core)  # model 名 → 生成的 dataclass
    if t.startswith("list["):
        return f"List[{inner}]"
    return inner


def compile_sdk(spec: dict[str, Any]) -> str:
    """生成 Python 客户端：types → dataclass，endpoints → 方法。"""
    api = spec["api"]
    lines = [
        _HDR,
        '"""' + api + ' 客户端（OneFact 同源编译）。"""',
        "from __future__ import annotations",
        "import json, urllib.request, urllib.parse, urllib.error",
        "from dataclasses import dataclass, field",
        "from typing import Any, List, Optional",
        "",
        f"API = {api!r}",
        f"VERSION = {spec['version']!r}",
        f"BASE_URL = {spec['baseUrl']!r}",
        f"SPEC_SHA256 = {spec_hash(spec)!r}",
        "",
    ]
    # dataclass：必填字段在前，可选字段带默认值
    for tname, fields in spec["types"].items():
        lines.append(f"@dataclass")
        lines.append(f"class {tname}:")
        ordered = sorted(fields.items(), key=lambda kv: (not kv[1]["required"], kv[0]))
        for fname, meta in ordered:
            pt = _py_type(meta["type"])
            if meta["required"]:
                lines.append(f"    {fname}: {pt}")
            else:
                default = "None" if pt.startswith("Optional") or pt in (
                    "str", "int", "float", "bool", "bytes", "Any") or pt.startswith("List") else "field(default=None)"
                lines.append(f"    {fname}: Optional[{pt}] = None")
        if not ordered:
            lines.append("    pass")
        doc = "  ".join(f"{f}:{m['doc']}" for f, m in ordered if m["doc"])
        lines.append(f"    # {doc}" if doc else "")
        lines.append("")

    lines += [
        "class ApiError(Exception):",
        "    def __init__(self, status: int, body: str):",
        "        self.status, self.body = status, body",
        "        super().__init__(f'HTTP {status}: {body[:200]}')",
        "",
        "class Client:",
        f'    """{api} 客户端。所有方法由规格编译，签名与契约一致。"""',
        "    def __init__(self, base_url: str = BASE_URL, timeout: float = 10.0):",
        "        self.base_url, self.timeout = base_url.rstrip('/'), timeout",
        "",
        "    def _call(self, method: str, path: str, *, query=None, body=None):",
        "        url = self.base_url + path",
        "        if query:",
        "            url += '?' + urllib.parse.urlencode(query)",
        "        data = json.dumps(body).encode() if body is not None else None",
        "        headers = {'Content-Type': 'application/json'} if data else {}",
        "        req = urllib.request.Request(url, data=data, headers=headers, method=method)",
        "        try:",
        "            with urllib.request.urlopen(req, timeout=self.timeout) as r:",
        "                raw = r.read().decode('utf-8')",
        "                return json.loads(raw) if raw else None",
        "        except urllib.error.HTTPError as e:  # noqa: F821",
        "            raise ApiError(e.code, e.read().decode('utf-8', 'replace')) from e",
        "",
    ]
    # 端点方法
    for ep in spec["endpoints"]:
        sig_parts: list[str] = []
        for p in ep["params"]:
            pt = _py_type(p["type"])
            if p["required"]:
                sig_parts.append(f"{p['name']}: {pt}")
            else:
                sig_parts.append(f"{p['name']}: Optional[{pt}] = None")
        sig = ", ".join(sig_parts)
        ret = f" -> {_py_type(ep['returns'])}" if ep["returns"] else ""
        doc = (ep["doc"] or f"{ep['method']} {ep['path']}").replace('"""', "'")
        lines.append(f"    def {ep['name']}(self{', ' + sig if sig else ''}){ret}:")
        lines.append(f'        """{doc}"""')
        lines.extend(_call_body(ep))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _call_body(ep: dict[str, Any]) -> list[str]:
    """生成一个端点方法体：路径替换 + query/body 分组 + _call。"""
    params = ep["params"]
    path_vars = [p["name"] for p in params if p["in"] == "path"]
    q = [p for p in params if p["in"] == "query"]
    b = [p for p in params if p["in"] == "body"]
    lines = [f"        path = {ep['path']!r}"]
    for pn in path_vars:
        lines.append(f"        path = path.replace('{{{pn}}}', str({pn}))")
    lines.append("        query = {" + ", ".join(f"{p['name']!r}: {p['name']}" for p in q) + "}"
                 if q else "        query = None")
    lines.append("        body = {" + ", ".join(f"{p['name']!r}: {p['name']}" for p in b) + "}"
                 if b else "        body = None")
    lines.append(f"        return self._call({ep['method']!r}, path, query=query, body=body)")
    return lines


def compile_tests(spec: dict[str, Any]) -> str:
    """生成契约测试：验证 SDK 的符号、签名、spec 哈希与规格一致。"""
    lines = [
        _HDR,
        '"""OneFact 契约测试：SDK 与规格出现漂移即失败。"""',
        "import inspect, unittest",
        f"import client as sdk",
        "",
        f"SPEC_SHA = {spec_hash(spec)!r}",
        "",
        "class ContractTest(unittest.TestCase):",
        "    def test_spec_hash(self):",
        "        self.assertEqual(sdk.SPEC_SHA256, SPEC_SHA)",
        "",
        "    def test_version(self):",
        f"        self.assertEqual(sdk.VERSION, {spec['version']!r})",
        "",
    ]
    for tname, fields in spec["types"].items():
        req = [f for f, m in fields.items() if m["required"]]
        lines.append(f"    def test_type_{tname}(self):")
        lines.append(f"        self.assertTrue(hasattr(sdk, {tname!r}))")
        for f in req:
            lines.append(f"        self.assertIn({f!r}, sdk.{tname}.__dataclass_fields__)")
        lines.append("")
    for ep in spec["endpoints"]:
        names = [p["name"] for p in ep["params"]]
        lines.append(f"    def test_endpoint_{ep['name']}(self):")
        lines.append(f"        self.assertTrue(hasattr(sdk.Client, {ep['name']!r}))")
        lines.append(f"        params = list(inspect.signature(sdk.Client.{ep['name']}).parameters)")
        lines.append(f"        self.assertEqual(params[1:], {names!r})")
        lines.append("")
    lines += ["", "if __name__ == '__main__':", "    unittest.main()", ""]
    return "\n".join(lines)


def compile_changelog(old: dict[str, Any] | None, new: dict[str, Any],
                      *, date: str = "") -> str:
    """从 diff 生成 CHANGELOG；date 显式传入，缺省省略以保证确定性。"""
    lines = [f"# {new['api']} CHANGELOG", ""]
    if date:
        lines += [f"Release date: {date}", ""]
    if old is None:
        lines += [f"## {new['version']} (initial)", "",
                  f"- 初始规格，{len(new['endpoints'])} 个端点，{len(new['types'])} 个类型。", ""]
        return "\n".join(lines)
    d = diff_specs(old, new)
    lines += [f"## {old['version']} → {new['version']}", ""]
    if not d["changes"]:
        lines += ["- 无契约变化。", ""]
        return "\n".join(lines)
    labels = {"breaking": "破坏性变更", "minor": "新增", "patch": "修订"}
    for level in ("breaking", "minor", "patch"):
        items = [c for c in d["changes"] if c["level"] == level]
        if not items:
            continue
        lines.append(f"### {labels[level]}")
        lines.append("")
        for c in items:
            lines.append(f"- `{c['target']}` — {c['detail']} ({c['kind']})")
        lines.append("")
    lines.append(f"建议语义版本：{d['requiredBump']}")
    lines.append("")
    return "\n".join(lines)


def compile_all(spec: dict[str, Any], out_dir, *,
                old: dict[str, Any] | None = None, date: str = "",
                langs: tuple[str, ...] = ("python",)) -> dict[str, str]:
    """编译全部产物到 out_dir，返回 {相对路径: sha256}（确定性）。

    ``langs`` 决定额外生成哪些语言的 SDK；默认只 python 保持旧行为。
    所有语言共用同一份 spec（同一 spec_hash）与同一 CHANGELOG，
    这是「同源编译」的可验证证据。
    """
    from pathlib import Path
    import hashlib
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    products: dict[str, str] = {}

    if "python" in langs:
        products.update({
            "client.py": compile_sdk(spec),
            "test_contract.py": compile_tests(spec),
        })
    # CHANGELOG 与规格快照与语言无关，始终只出一份
    products["CHANGELOG.md"] = compile_changelog(old, spec, date=date)
    products["spec.snapshot.json"] = __import__("json").dumps(
        {k: v for k, v in spec.items() if k != "source"},
        ensure_ascii=False, sort_keys=True, indent=1) + "\n"

    extra = [lang for lang in langs if lang != "python"]
    if extra:
        from .backends import compile_backend
        for lang in sorted(set(extra)):
            for name, text in compile_backend(lang, spec).items():
                products[f"{lang}/{name}"] = text

    digests: dict[str, str] = {}
    for name, text in sorted(products.items()):
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8", newline="\n")
        digests[name] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return digests
