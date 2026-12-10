"""把规格版本封成 Capsule 胶囊：复用 ai-capsule 内核，不重复造轮子。

OneFact 管「契约怎么变」，Capsule 管「这一版怎么复现」。
每个版本 = 规格快照 + 同源编译产物 + 编译器锚点，一起封进胶囊。

自包含设计
----------
配方不引用机器上的原始规格路径（换机器必然失效），而是引用胶囊内的
``spec.snapshot.json``：pack 时作为参数文件封进去，replay 时内核先把它还原到
输出目录，配方再从 ``{{OUT}}/spec.snapshot.json`` 读。有上一版时连
``prev.snapshot.json`` 一起带上，CHANGELOG 也能逐字节复现。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from .spec import load_spec


def _load_capsule():
    """soft import：capsule 内核作为同级工具复用，找不到给清晰错误。"""
    candidates = []
    env = os.environ.get("CAPSULE_HOME")
    if env:
        candidates.append(Path(env))
    candidates += [
        Path(__file__).resolve().parent.parent.parent / "ai-capsule",
        Path("D:/ai-capsule"),
    ]
    for c in candidates:
        if (c / "capsule" / "core.py").is_file():
            if str(c) not in sys.path:
                sys.path.insert(0, str(c))
            break
    try:
        from capsule import core as capsule_core  # type: ignore
        return capsule_core
    except ImportError as e:
        raise RuntimeError(
            "需要 ai-capsule 内核：设置 CAPSULE_HOME 指向其仓库，"
            "或把它放在 onefact 同级目录。"
        ) from e


def _write_snapshot(spec: dict[str, Any], dest: Path) -> None:
    """写规范化规格快照（去 source 元数据，稳定排序）。"""
    dest.write_text(
        json.dumps({k: v for k, v in spec.items() if k != "source"},
                   ensure_ascii=False, sort_keys=True, indent=1) + "\n",
        encoding="utf-8", newline="\n")


def make_recipe(*, has_prev: bool, langs: tuple[str, ...]) -> dict[str, Any]:
    """生成自包含配方：命令引用胶囊内的规格快照，不碰机器上的原始路径。"""
    C = _load_capsule()
    argv = [sys.executable, "-m", "onefact.cli", "compile",
            "--spec", "{{OUT}}/spec.snapshot.json", "--out", "{{OUT}}"]
    if has_prev:
        argv += ["--prev", "{{OUT}}/prev.snapshot.json"]
    for lang in langs:
        if lang != "python":
            argv += ["--lang", lang]
    return C.make_recipe(argv, cwd=".", captured=True,
                         notes="OneFact 同源编译；规格/上版快照随胶囊走，重放自包含")


def snapshot(spec_path: Path, artifact_dir: Path, out: Path, *,
             root: Path, prev_path: Path | None = None,
             date: str = "", spec_rel: str = "",
             langs: tuple[str, ...] = ("python",)) -> Path:
    """把规格版本封成胶囊：产物全进签名，编译器与规格作锚点。"""
    from . import compile as COMP
    C = _load_capsule()

    spec = load_spec(spec_path)
    old = load_spec(prev_path) if prev_path else None
    artifact_dir = Path(artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    COMP.compile_all(spec, artifact_dir, old=old, date=date, langs=langs)
    # 规格快照（当前 + 上版）写进产物目录，作为参数随胶囊封存、重放还原
    _write_snapshot(spec, artifact_dir / "spec.snapshot.json")
    if old is not None:
        _write_snapshot(old, artifact_dir / "prev.snapshot.json")

    param_files = ["spec.snapshot.json"] + (["prev.snapshot.json"] if old else [])
    # CHANGELOG 依赖 date；若传了 date，配方也要带，否则重放产物哈希会变
    recipe = make_recipe(has_prev=old is not None, langs=langs)
    if date:
        recipe["argv"] += ["--date", date]

    anchor = ["onefact/*.py"] + ([spec_rel] if spec_rel else [])
    return C.pack(
        artifact_dir, out, root=root,
        subject=f"onefact-{spec['api']}-{spec['version']}",
        recipe=recipe,
        signature=(),  # 全部产物都进签名
        anchor_globs=anchor,
        param_globs=tuple(param_files),
    )
