"""Shared writing instruction for reader-facing analysis."""

from typing import Any


READER_STYLE = (
    "写给读者的标题、摘要和分析正文，直接写市场发生了什么、依据是什么、对当前判断有什么影响。"
    "删去只说“暂不支持”“不能证明”“不能确认”或同义套话的句子，不用换词重说。"
    "有分歧就写出互相抵消的事实。资料缺失确实影响判断时，只在相关处点明缺哪项观测、"
    "现有材料能判断到哪里，或哪项新变化会让判断改变。无关缺项留在证据记录。"
    "保留引文原意、事实中的否定、风险条件、质量状态和所有必填字段，不把未知写成确定。"
)


def with_reader_style(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if messages and messages[0].get("role") in {"system", "developer"}:
        first = messages[0]
        if isinstance(first.get("content"), str):
            return [{**first, "content": first["content"] + "\n\n" + READER_STYLE}, *messages[1:]]
    return [{"role": "system", "content": READER_STYLE}, *messages]
