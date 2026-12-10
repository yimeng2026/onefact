"""OneFact：API 契约单一事实源 → SDK/测试/changelog 同源编译 + 破坏性门禁 + 胶囊封存。"""

from .spec import SpecError, load_spec, normalize, semver, spec_hash, SPEC_VERSION
from .diff import (BREAKING, MINOR, PATCH, NONE, check_version, diff_specs)
from .compile import compile_all, compile_changelog, compile_sdk, compile_tests
from .ci import gate as ci_gate, gate_with_approval as ci_gate_with_approval
from .adapters import adapt_openapi, load_openapi
from .backends import compile_backend
from .approval import (APPROVAL_SCHEMA, ApprovalError, breaking_fingerprint,
                       create_approval, verify_approval, load_approval, save_approval)

__all__ = [
    "SpecError", "load_spec", "normalize", "semver", "spec_hash", "SPEC_VERSION",
    "BREAKING", "MINOR", "PATCH", "NONE", "check_version", "diff_specs",
    "compile_all", "compile_changelog", "compile_sdk", "compile_tests",
    "ci_gate", "ci_gate_with_approval", "adapt_openapi", "load_openapi", "compile_backend",
    "APPROVAL_SCHEMA", "ApprovalError", "breaking_fingerprint", "create_approval",
    "verify_approval", "load_approval", "save_approval",
]
