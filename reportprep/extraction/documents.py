"""Locate approved source documents and preserve their original evidence positions."""

from dataclasses import dataclass
from pathlib import Path
import re


TRAINING_IDS = ("02", "03", "04", "05", "06", "08", "11", "14", "15", "16", "17")
NEGATIVE_ID = "19"
BUILD_IDS = (*TRAINING_IDS, NEGATIVE_ID)


@dataclass(frozen=True)
class Passage:
    section: str
    text: str
    start: int
    line: int


def source_files(directory: Path, selected: tuple[str, ...]) -> dict[str, Path]:
    if not directory.is_dir():
        raise ValueError(f"找不到来源目录 {directory}")
    if not set(selected) <= set(BUILD_IDS):
        raise ValueError("这个命令只接受建库样本和 19 号负例")
    files = {}
    for path in directory.glob("*.md"):
        match = re.fullmatch(r"(\d\d)(?:_.*)?", path.stem)
        if match and match[1] in selected:
            if match[1] in files:
                raise ValueError(f"{directory} 存在两个 {match[1]} 号 Markdown")
            files[match[1]] = path
    missing = [case for case in selected if case not in files]
    if missing:
        raise ValueError(f"{directory} 缺少建库样本 {', '.join(missing)}")
    return files


def passage(markdown: str, heading: str, depth: int) -> Passage:
    hashes = "#" * depth
    found = re.search(rf"^{hashes}\s+{re.escape(heading)}\.?(?:[ \t]+[^\n]*)?$", markdown, re.M)
    if not found:
        raise ValueError(f"缺少第 {heading} 节")
    start = found.end()
    boundary = re.search(rf"^#{{1,{depth}}} ", markdown[start:], re.M)
    end = start + boundary.start() if boundary else len(markdown)
    while start < end and markdown[start].isspace():
        start += 1
    return Passage(heading, markdown[start:end].rstrip(), start, markdown.count("\n", 0, start) + 1)


def output_dictionary(markdown: str) -> dict | None:
    """Keep the ordered report field mappings from section 2.3 when its table supplies them."""
    try:
        section = passage(markdown, "2.3", 3)
    except ValueError:
        return None
    rows = [(i, [c.strip() for c in line.strip().strip("|").split("|")])
            for i, line in enumerate(section.text.splitlines()) if line.startswith("|")]
    if not rows or rows[0][1][:2] != ["字段", "类型"] or len(rows[0][1]) < 3 or "来源" not in rows[0][1][2]:
        return None
    fields = []
    for _, cells in rows[2:]:
        if len(cells) < 3 or not cells[2]:
            return None
        field = {"name": cells[0].strip("`")}
        # Branch-specific fields may document two expressions in the same cell.
        expression = re.fullmatch(r"(?:常量\s*)?`([^`]+)`(?:[（(].*[)）])?", cells[2])
        if expression:
            field["expression"] = expression[1]
        if not expression or cells[2] != f"`{expression[1]}`":
            field["source_note"] = cells[2]
        fields.append(field)
    if not fields:
        return None
    return {"fields": fields, "lines": [section.line + rows[2][0], section.line + rows[-1][0]]}


def reasoning_steps(source: Passage) -> list[dict]:
    """Preserve each documented step, including indented calculations and source qualifications."""
    matches = list(re.finditer(r"^(\d+)\.\s+\*\*([^\n]+?)\*\*", source.text, re.M))
    steps = []
    for index, item in enumerate(matches):
        limit = matches[index + 1].start() if index + 1 < len(matches) else len(source.text)
        text = source.text[item.start() : limit]
        # A block quote or horizontal rule starts separate commentary after the numbered list.
        text = re.split(r"\n\s*\n(?=>|---)", text, maxsplit=1)[0].rstrip()
        steps.append(
            {
                "order": int(item[1]),
                "title": item[2],
                "text": text,
                "section": source.section,
                "start_char": source.start + item.start(),
                "end_char": source.start + item.start() + len(text),
                "line": source.line + source.text.count("\n", 0, item.start()),
            }
        )
    return steps


def reasoning_notes(source: Passage) -> list[dict]:
    return [
        {
            "text": match[0],
            "section": source.section,
            "start_char": source.start + match.start(),
            "end_char": source.start + match.end(),
            "line": source.line + source.text.count("\n", 0, match.start()),
        }
        for match in re.finditer(r"^>[^\n]*(?:\n>[^\n]*)*", source.text, re.M)
    ]
