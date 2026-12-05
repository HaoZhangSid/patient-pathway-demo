"""读出患者页脚本里写死的界面文字（字符串字面量），供按需翻译时核对“这句确实是界面文字”。

用简单的逐字符扫描代替正则：模板字符串里的 ${...}、注释和正则字面量都会让正则错位，
漏掉大部分界面文字。只收不含 ${} 的完整字符串；模板字符串只收没有插值的那一种。
"""
from __future__ import annotations

import re
from pathlib import Path

# 这些字符后面出现的 “/” 是正则字面量的开头，而不是除号。
_REGEX_PRECEDERS = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_KEYWORDS = ("return", "typeof", "case", "in", "of", "delete", "void", "throw", "new")


def js_string_literals(source: str) -> list[str]:
    literals: list[str] = []
    i, n = 0, len(source)
    last_significant = ""
    last_word = ""
    template_stack: list[int] = []  # 每层模板插值里的大括号深度
    while i < n:
        char = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if char == "/" and nxt == "/":
            end = source.find("\n", i)
            i = n if end < 0 else end
            continue
        if char == "/" and nxt == "*":
            end = source.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        if char in "\"'":
            j, buffer = i + 1, []
            while j < n and source[j] != char and source[j] != "\n":
                if source[j] == "\\" and j + 1 < n:
                    buffer.append(source[j:j + 2])
                    j += 2
                    continue
                buffer.append(source[j])
                j += 1
            literals.append(_unescape("".join(buffer)))
            i, last_significant, last_word = j + 1, char, ""
            continue
        if char == "`" or (char == "}" and template_stack and template_stack[-1] == 0):
            if char == "}":
                template_stack.pop()
            j, buffer, interpolated = i + 1, [], char == "}"
            while j < n and source[j] != "`":
                if source[j] == "\\" and j + 1 < n:
                    buffer.append(source[j:j + 2])
                    j += 2
                    continue
                if source[j] == "$" and j + 1 < n and source[j + 1] == "{":
                    interpolated = True
                    template_stack.append(0)
                    break
                buffer.append(source[j])
                j += 1
            if j < n and source[j] == "`":
                if not interpolated:
                    literals.append(_unescape("".join(buffer)))
                i = j + 1
            else:
                i = j + 2  # 跳过 “${”
            last_significant, last_word = "`", ""
            continue
        if char == "{" and template_stack:
            template_stack[-1] += 1
        elif char == "}" and template_stack:
            template_stack[-1] -= 1
        if char == "/" and (not last_significant or last_significant in _REGEX_PRECEDERS or last_word in _REGEX_KEYWORDS):
            j, in_class = i + 1, False
            while j < n and source[j] != "\n":
                if source[j] == "\\":
                    j += 2
                    continue
                if source[j] == "[":
                    in_class = True
                elif source[j] == "]":
                    in_class = False
                elif source[j] == "/" and not in_class:
                    break
                j += 1
            i = j + 1
            while i < n and source[i].isalpha():
                i += 1
            last_significant, last_word = ")", ""
            continue
        if char.isalnum() or char in "_$":
            j = i
            while j < n and (source[j].isalnum() or source[j] in "_$"):
                j += 1
            last_word, last_significant = source[i:j], "a"
            i = j
            continue
        if not char.isspace():
            last_significant, last_word = char, ""
        i += 1
    return literals


def _unescape(value: str) -> str:
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", lambda m: chr(int(m.group(1)[1:], 16)) if m.group(1)[0] == "u" else
                  {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), value)


def patient_ui_literals(web: Path) -> frozenset[str]:
    found: set[str] = set()
    for path in [web / "app.js", web / "patient-ui.js", *sorted((web / "ui").glob("*.js"))]:
        if path.name in {"i18n-strings.js", "user-guide.js"}:
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for value in js_string_literals(source):
            if re.search(r"[A-Za-z]{2}", value):
                found.add(value.strip())
    # 患者页 HTML 外壳里的固定文字（跳转链接、读屏标签、加载提示）。
    try:
        shell = (web / "patient.html").read_text(encoding="utf-8")
    except OSError:
        shell = ""
    for match in re.finditer(r'>([^<>]+)<|(?:aria-label|placeholder|title|alt)="([^"]+)"', shell):
        value = (match.group(1) or match.group(2) or "").strip()
        if re.search(r"[A-Za-z]{2}", value):
            found.add(value)
    return frozenset(found)
