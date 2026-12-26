"""Inventory logical rows first, then interpret a small allowlist of TeX nodes.

We never expand commands or ask a TeX engine to read a manuscript. A data row
that cannot be interpreted still has an identity and a place in the report.
"""

import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, replace

from pylatexenc.latexwalker import (
    LatexCharsNode,
    LatexCommentNode,
    LatexEnvironmentNode,
    LatexGroupNode,
    LatexMacroNode,
    LatexMathNode,
    LatexSpecialsNode,
    LatexWalker,
    LatexWalkerParseError,
    get_default_latex_context_db,
)
from pylatexenc.macrospec import EnvironmentSpec, MacroSpec

CONTEXT = get_default_latex_context_db()
BOXES = {"resizebox": "*{{{", "scalebox": "{[{", "adjustbox": "{{"}
TABS = {"tabular": "[{", "tabular*": "{[{", "tabularx": "{[{"}
CONTEXT.add_context_category(
    "paper-tables",
    macros=[
        MacroSpec("caption", "*[{"),
        MacroSpec("textnormal", "{"),
        MacroSpec("tabularnewline", "["),
        *(MacroSpec(n, args) for n, args in BOXES.items()),
        *(MacroSpec(n, "[") for n in ("toprule", "bottomrule", "midrule", "addlinespace")),
    ],
    environments=[EnvironmentSpec(n, args) for n, args in TABS.items()],
    prepend=True,
)
WRAPPERS = {
    "textbf",
    "textit",
    "textrm",
    "textnormal",
    "textsf",
    "emph",
    "mathbf",
    "mathit",
    "mathrm",
    "underline",
    "text",
    "mbox",
}
RULES = {"hline", "toprule", "midrule", "bottomrule", "addlinespace"}
SYMBOLS = {"pm": " ± ", "%": "%", "_": "_", "&": "&", ",": " ", "!": " ", ";": " ", " ": " ", "quad": " "}
NUMBER = r"([0-9]{1,6}(?:\.[0-9]{1,12})?)"
PAIR = re.compile(NUMBER + r"\s*%?\s*±\s*" + NUMBER + r"\s*%?")
HEADER = re.compile(
    r"(?:variant|setting|method|model|configuration|approach|experiment|方法|模型|设置|配置|实验组|方案)",
    re.I,
)


@dataclass(frozen=True)
class Claim:
    line: int
    label: str
    mean: str | None = None
    sd: str | None = None
    error: str | None = None


def _text(nodes):
    chunks = []
    for node in nodes:
        if isinstance(node, LatexCommentNode):
            continue
        if isinstance(node, LatexCharsNode):
            chunks.append(node.chars)
        elif isinstance(node, (LatexGroupNode, LatexMathNode)):
            chunks.append(_text(node.nodelist))
        elif isinstance(node, LatexMacroNode) and node.macroname in WRAPPERS:
            args = node.nodeargd.argnlist
            if len(args) != 1 or not isinstance(args[0], LatexGroupNode):
                raise ValueError("invalid formatting group")
            chunks.append(_text(args[0].nodelist))
        elif isinstance(node, LatexMacroNode) and node.macroname in SYMBOLS:
            chunks.append(SYMBOLS[node.macroname])
        elif isinstance(node, LatexSpecialsNode) and node.specials_chars in ("~", "\n\n"):
            chunks.append(" ")
        else:
            raise ValueError("unknown TeX construct")
    return "".join(chunks)


def _last_group(node):
    arg = node.nodeargd.argnlist[-1]
    if not isinstance(arg, LatexGroupNode):
        raise ValueError("请检查命令参数的花括号")
    return arg


def _layout(nodes):
    """Only descend into known layout bodies, never definitions or arbitrary arguments."""
    for node in nodes:
        if isinstance(node, LatexEnvironmentNode) and node.environmentname in (
            "document",
            "center",
            "threeparttable",
            "adjustbox",
            "small",
            "footnotesize",
        ):
            yield from _layout(node.nodelist)
        elif isinstance(node, LatexMacroNode) and node.macroname in BOXES:
            yield from _layout(_last_group(node).nodelist)
        else:
            yield node


def _macro_args(nodes, name):
    for node in nodes:
        if isinstance(node, LatexMacroNode) and node.macroname == name:
            yield _last_group(node)


def _labels(nodes):
    groups = [nodes, *(c.nodelist for c in _macro_args(nodes, "caption"))]
    return [arg.latex_verbatim()[1:-1].strip() for group in groups for arg in _macro_args(group, "label")]


def _tabular(source, table_id, n):
    nodes = list(
        _layout(LatexWalker(source, latex_context=CONTEXT, tolerant_parsing=False).get_latex_nodes()[0])
    )
    scopes = [
        list(_layout(t.nodelist))
        for t in nodes
        if isinstance(t, LatexEnvironmentNode) and t.environmentname in ("table", "table*")
    ]
    targets = [s for s in (scopes or [nodes]) if table_id in _labels(s)]
    if len(targets) != 1 or _labels(targets[0]).count(table_id) != 1:
        raise ValueError("无法唯一定位目标表的 label")
    group = targets[0]
    titles = list(_macro_args(group, "caption"))
    if len(titles) != 1:
        raise ValueError("请在目标表的 caption 中声明 n")
    title = re.sub(r"(?<!\\)%[^\n]*", "", titles[0].latex_verbatim())
    counts = re.findall(r"\bn\s*=\s*([0-9]+)(?![\w/]|\.\d)", title)
    if len(counts) != 1 or int(counts[0]) != n:
        raise ValueError("caption n and seed contract disagree")
    tabs = [t for t in group if isinstance(t, LatexEnvironmentNode) and t.environmentname in TABS]
    if len(tabs) != 1:
        raise ValueError("每个目标表须有一个可定位的 tabular")
    return tabs[0].nodelist


def _rows(nodes, source):
    starts = [m.end() for m in re.finditer("\n", source)]
    cells, line = [[]], None
    for node in nodes:
        if isinstance(node, LatexCommentNode):
            continue
        if isinstance(node, LatexMacroNode):
            if node.macroname in ("\\", "tabularnewline"):
                if line is not None:
                    yield line, cells
                cells, line = [[]], None
                continue
            if line is None and node.macroname in RULES:
                continue
        if line is None:
            content = node.latex_verbatim()
            if not content.strip():
                continue
            start = node.pos + len(content) - len(content.lstrip())
            line = 1 + bisect_right(starts, start)
        if isinstance(node, LatexSpecialsNode) and node.specials_chars == "&":
            cells.append([])
        else:
            cells[-1].append(node)
    if line is not None:
        yield line, cells


def _parse(source, table_id, n, variants):
    items = []
    for line, cells in _rows(_tabular(source, table_id, n), source):
        label = ""
        try:
            label = " ".join(_text(cells[0]).split())
        except ValueError:
            pass
        fallback = label or f"第 {line} 行"
        if len(cells) != 2:
            items.append(Claim(line, fallback, error="column_count"))
            continue
        try:
            value = _text(cells[1]).strip()
        except ValueError:
            items.append(Claim(line, fallback, error="unknown_markup"))
            continue
        if (
            not items
            and label not in variants
            and HEADER.fullmatch(label)
            and re.fullmatch(
                r"(?:test\s+)?(?:accuracy|acc\.?|准确率|正确率)\s*(?:[（(]?\s*%\s*[）)]?)?", value, re.I
            )
        ):
            continue
        pair = PAIR.fullmatch(value)
        if not label or not pair:
            items.append(Claim(line, fallback, error="unknown_markup" if not label else "unsupported_value"))
        elif label not in variants:
            items.append(Claim(line, label, *pair.groups(), error="unknown_variant"))
        else:
            items.append(Claim(line, label, *pair.groups()))
    if not items or len(items) > 500:
        raise ValueError("目标表需包含 1 至 500 个数据行")
    counts = Counter(item.label for item in items)
    return [replace(t, error="duplicate_label") if counts[t.label] > 1 else t for t in items]


def parse_table(source, table_id, n, variants):
    try:
        if len(source) > 1_000_000:
            raise ValueError("表格输入过长")
        return _parse(source, table_id, n, variants)
    except (LatexWalkerParseError, RecursionError, IndexError, ValueError) as exc:
        detail = str(exc) if type(exc) is ValueError else "请检查括号、环境和公式边界"
        raise ValueError(f"覆盖范围未知，已停止核查：{detail}") from exc
