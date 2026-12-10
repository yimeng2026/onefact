"""适配层：把外部规格格式转换成 OneFact 最小 IR。

适配是有损的。每个适配器返回 ``(spec, report)``，report 如实列出丢弃/近似的语义，
调用方可以决定接不接受——绝不假装无损。
"""

from .openapi import AdapterError, adapt_openapi, load_openapi

__all__ = ["AdapterError", "adapt_openapi", "load_openapi"]
