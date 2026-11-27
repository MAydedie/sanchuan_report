"""Search a local snapshot of physical table names and their DDL comments."""

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

HEADER = re.compile(r"^-- -+ (\w+\.\w+) -+[ \t]*\r?$", re.MULTILINE)
COLUMN = re.compile(r"^  \x60([^\x60]+)\x60[ \t]+(.*)$", re.MULTILINE)
COMMENT = re.compile(r"\bCOMMENT\s*(?:=\s*)?'((?:\\.|''|[^'\\])*)'", re.I)
TABLE_OPTIONS = re.compile(r"^\) ENGINE=.*$", re.MULTILINE | re.I)
WORDS = re.compile(r"[\u3400-\u9fff]+|[a-zA-Z][a-zA-Z0-9_]*")
REQUEST_VERBS = re.compile(r"请帮我|统计|查询|列出|汇总|展示|每一个|每个|一行|按照")


def comment(text):
    match = COMMENT.search(text)
    return match[1].replace("''", "'").replace("\\'", "'") if match else ""


def read_ddl(path):
    text = path.read_text(encoding="utf-8-sig")
    headers = list(HEADER.finditer(text))
    if not headers:
        raise ValueError(f"没有找到库表头信息，请使用带库名注释的 DDL 导出文件：{path}")
    result = {}
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        block = text[header.end() : end]
        options = TABLE_OPTIONS.search(block)
        if re.search(r"(?im)^CREATE TABLE\b", block):
            kind = "table"
        elif re.search(r"(?im)^CREATE[^\n]*\bVIEW\b", block):
            kind = "view"
        else:
            raise ValueError(f"无法识别结构类型：{header[1]}")
        result[header[1]] = {
            "kind": kind,
            "description": comment(options[0]) if options else "",
            "columns": {name: comment(definition) for name, definition in COLUMN.findall(block)},
        }
    return result


def terms(text):
    tokens = set()
    for word in WORDS.findall(text.lower()):
        if word.isascii():
            tokens.add(word)
            tokens.update(part for part in word.split("_") if len(part) >= 3)
        else:
            tokens.update(word[i : i + 2] for i in range(len(word) - 1))
    return tokens


class SchemaCatalog:
    def __init__(self, path):
        self.path = Path(path)
        self.tables = (
            json.loads(self.path.read_text(encoding="utf-8"))["tables"] if self.path.is_file() else {}
        )
        keys_path = self.path.parent / "schema_keys.json"
        self.keys = json.loads(keys_path.read_text(encoding="utf-8"))["tables"] if keys_path.is_file() else {}
        self.index = []
        frequencies = Counter()
        for full, entry in self.tables.items():
            name = full.split(".", 1)[1]
            labels = terms(entry["description"]) | terms(name)
            cols = {col: terms(col) | terms(label) for col, label in entry["columns"].items()}
            all_terms = labels.union(*cols.values())
            frequencies.update(all_terms)
            self.index.append((full, labels, cols, all_terms))
        self.weights = {word: math.log1p(len(self.tables) / count) for word, count in frequencies.items()}

    def search(self, text, limit=8):
        query = terms(REQUEST_VERBS.sub(" ", text))
        ranked = []
        for full, labels, cols, all_terms in self.index:
            hits = query & all_terms
            if not hits:
                continue
            label_hits = hits & labels
            score = sum(self.weights[word] for word in hits)
            # A short, specific table label is stronger evidence than a match in a long note.
            label_length = len(self.tables[full]["description"] or full.split(".", 1)[1])
            score += sum(self.weights[word] for word in label_hits) * (3 + 6 / math.sqrt(label_length))
            name = full.split(".", 1)[1]
            if name in query:
                score += 100
            ranked.append((score, full, cols))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        results = []
        for score, full, cols in ranked[:limit]:
            if score < max(2.5, ranked[0][0] * 0.2):
                break
            entry = self.tables[full]
            field_scores = {col: sum(self.weights[t] for t in query & keys) for col, keys in cols.items()}
            selected = sorted(cols, key=lambda col: -field_scores[col])[:12]
            results.append(
                {
                    "table": full,
                    "description": entry["description"],
                    "kind": entry["kind"],
                    "columns": {c: entry["columns"][c] for c in selected},
                    "source": self.path.name,
                }
            )
        return results


def main():
    parser = argparse.ArgumentParser(description="从带全限定库表头的本地 DDL 建立表结构候选目录")
    parser.add_argument("ddl", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    tables = {}
    for path in args.ddl:
        for name, entry in read_ddl(path).items():
            if name in tables and tables[name] != entry:
                raise ValueError(f"导出文件包含相互冲突的结构：{name}")
            tables[name] = entry
    packet = {"format_version": "1.0", "source_files": [path.name for path in args.ddl], "tables": tables}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=args.output.parent, encoding="utf-8", delete=False) as handle:
        temp_path = Path(handle.name)
        try:
            json.dump(packet, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.close()
            temp_path.replace(args.output)
        finally:
            handle.close()
            temp_path.unlink(missing_ok=True)
    print(f"{len(tables)} objects -> {args.output}")


if __name__ == "__main__":
    main()
