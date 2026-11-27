"""Extract declared identifier constraints from the MySQL DDL snapshots used by the table catalog."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .schema_catalog import HEADER

IDENTIFIER = r"\x60([^\x60]+)\x60"
KEYS = re.compile(
    r"^\s*(PRIMARY\s+KEY|UNIQUE\s+(?:KEY|INDEX)\s+" + r"\x60[^\x60]+\x60" + r")\s*\(([^)]+)\)", re.I | re.M
)
FOREIGN = re.compile(
    r"FOREIGN\s+KEY\s*\(([^)]+)\)\s*REFERENCES\s+(?:"
    + IDENTIFIER
    + r"\s*\.\s*)?"
    + IDENTIFIER
    + r"\s*\(([^)]+)\)",
    re.I,
)
PLAIN_COLUMNS = re.compile(r"\s*\x60[^\x60]+\x60(?:\s*,\s*\x60[^\x60]+\x60)*\s*")
COLUMN_TYPE = re.compile(r"^  \x60([^\x60]+)\x60\s+([A-Za-z]+)", re.M)


def extract_keys(paths):
    tables, sources = {}, {}
    for path in paths:
        contents = path.read_bytes()
        sources[path.name] = hashlib.sha256(contents).hexdigest()
        text = contents.decode("utf-8-sig")
        headers = list(HEADER.finditer(text))
        if not headers:
            raise ValueError(f"缺少全限定表名标记：{path.name}")
        for i, match in enumerate(headers):
            full = match[1]
            db = full.split(".", 1)[0]
            sql = text[match.end() : headers[i + 1].start() if i + 1 < len(headers) else len(text)]
            entry = {"primary": [], "unique": [], "foreign": [], "types": dict(COLUMN_TYPE.findall(sql))}
            for typ, fields in KEYS.findall(sql):
                # A prefix index or expression does not establish uniqueness of this column list.
                if not PLAIN_COLUMNS.fullmatch(fields):
                    continue
                names = re.findall(IDENTIFIER, fields)
                if typ.upper().startswith("PRIMARY"):
                    entry["primary"] = names
                else:
                    entry["unique"].append(names)
            for left, target_db, target, right in FOREIGN.findall(sql):
                entry["foreign"].append(
                    {
                        "target": f"{target_db or db}.{target}",
                        "keys": list(
                            map(
                                list,
                                zip(re.findall(IDENTIFIER, left), re.findall(IDENTIFIER, right), strict=True),
                            )
                        ),
                    }
                )
            if full in tables and tables[full] != entry:
                raise ValueError(f"重复表定义冲突：{full}")
            tables[full] = entry
    return {"sources_sha256": sources, "tables": tables}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ddl", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    data = extract_keys(args.ddl)
    with NamedTemporaryFile("w", dir=args.output.parent, encoding="utf-8", delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
        tmp = Path(f.name)
    tmp.replace(args.output)
    print(f"{len(data['tables'])} tables")


if __name__ == "__main__":
    main()
