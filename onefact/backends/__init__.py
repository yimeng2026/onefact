"""多语言 SDK 后端：同一份规格 → 不同语言的客户端，共用 spec_hash / diff / 门禁。

每个后端返回 ``dict[文件名, 内容字符串]``，由 compile_all 统一落盘与哈希。
确定性纪律与 Python 后端相同：产物里不写时间、不写绝对路径。
"""

from . import typescript, golang

BACKENDS = {
    "python": None,        # 由主 compile.py 处理（历史产物名兼容）
    "typescript": typescript.compile,
    "ts": typescript.compile,
    "go": golang.compile,
    "golang": golang.compile,
}


def compile_backend(lang: str, spec: dict) -> dict[str, str]:
    fn = BACKENDS.get(lang.lower())
    if fn is None:
        raise ValueError(f"未知后端 {lang!r}；可选：{', '.join(BACKENDS)}")
    return fn(spec)


__all__ = ["BACKENDS", "compile_backend"]
