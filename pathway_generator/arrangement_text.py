"""对预约正文做确定性整理，同时保留可引用的原文范围。"""


def normalized_arrangement_text(content: str, preparation: str | None) -> tuple[str, str]:
    """返回预约事实文字和一段连续的来源锚点。

    准备事项可位于预约正文中间。整理后的事实文字允许连接两侧内容，
    但适用范围必须锚定在真实存在的单段原文，不能把整理结果当引文。
    """
    if not isinstance(preparation, str) or not preparation:
        return content, content
    start = content.find(preparation)
    if start < 0 or content.find(preparation, start + len(preparation)) >= 0:
        return content, content

    before = content[:start]
    after = content[start + len(preparation):]
    normalized = (before.rstrip() + " " + after.lstrip()).strip()
    scope_quote = before.strip() or after.strip() or content
    return normalized or content, scope_quote
