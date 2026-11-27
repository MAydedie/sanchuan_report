"""Rebuild evidence with python -m reportprep.extraction."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from sqlglot.errors import SqlglotError

from reportprep.config import load_settings
from reportprep.llm.client import DeepSeekClient, DeepSeekError
from .documents import BUILD_IDS, NEGATIVE_ID, output_dictionary, passage, reasoning_notes, reasoning_steps, source_files
from .sql_evidence import FENCED_QUERY, read_blocks
from .text_evidence import DeepSeekExtractorModel, extract_mentions


DATA = Path(__file__).resolve().parents[2] / "data"
EVIDENCE = DATA / "extraction_evidence.json"


def build_evidence(source_dir: Path, selected=BUILD_IDS, model=None) -> dict:
    files = source_files(source_dir, selected)
    cases = {}
    for case_id in selected:
        path = files[case_id]
        raw = path.read_bytes()
        markdown = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        record = {
            "id": case_id,
            "title": markdown.splitlines()[0].removeprefix("# ").strip(),
            "source": path.name,
            "source_sha256": hashlib.sha256(raw).hexdigest(),
        }
        if case_id == NEGATIVE_ID:
            if not re.search(r"`dataSets`\s*数量\s*\|\s*\*\*0\*\*", markdown) or FENCED_QUERY.search(
                markdown
            ):
                raise ValueError("19 号来源已变化，需要重新确认空数据集")
            cases[case_id] = {
                **record,
                "status": "needs_source",
                "request": "",
                "mentions": [],
                "mention_method": "none",
                "rejected_mentions": 0,
                "reasoning_steps": [],
                "reasoning_notes": [],
                "sql_blocks": [],
                "reason": "来源注明 dataSets 数量为 0，且未提供查数 SQL。",
            }
            continue
        request = passage(markdown, "1.1", 3)
        reasoning = passage(markdown, "2.2", 3)
        sql_blocks = read_blocks(passage(markdown, "3", 2))
        mentions = []
        rejected = 0
        for source in (request, reasoning):
            extracted, dropped = extract_mentions(source, model)
            mentions.extend(extracted)
            rejected += dropped
        cases[case_id] = {
            **record,
            "status": "available",
            **({"output_dictionary": dictionary} if (dictionary := output_dictionary(markdown)) else {}),
            "request": request.text.split("\n\n")[0].strip("*"),
            "mentions": mentions,
            "rejected_mentions": rejected,
            "reasoning_steps": reasoning_steps(reasoning),
            "reasoning_notes": reasoning_notes(reasoning),
            "sql_blocks": sql_blocks,
            "mention_method": "langextract_model" if model else "lexicon_langextract_alignment",
        }
    return {
        "format_version": "1.0",
        "offset_basis": "Unicode code points, zero-based half-open offsets after BOM removal and LF normalization; one-based lines.",
        "cases": cases,
    }


def save(path: Path, result: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as file:
            staging = Path(file.name)
            json.dump(result, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(staging, path)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="从赤峰建库来源提取原文词项和第 3 节 SQL 结构证据。")
    parser.add_argument("--case", choices=BUILD_IDS, help="只构建一个建库样本或负例 19")
    parser.add_argument("--source-dir", type=Path, default=DATA / "sources")
    parser.add_argument(
        "--output", type=Path, help="完整集默认写入 data/extraction_evidence.json，单例默认单独保存"
    )
    parser.add_argument(
        "--with-text", action="store_true", help="用配置的 DeepSeek 对第 1.1、2.2 节执行 LangExtract 模型提取"
    )
    args = parser.parse_args()
    output = args.output or (DATA / f"extraction_{args.case}.json" if args.case else EVIDENCE)
    if args.case and output.resolve() == EVIDENCE.resolve():
        parser.error("单案例输出请使用独立 JSON 文件，以保留完整建库证据。")
    try:
        model = None
        if args.with_text and args.case != NEGATIVE_ID:
            settings = load_settings()
            settings.require_api_key()
            model = DeepSeekExtractorModel(DeepSeekClient(settings))
        result = build_evidence(args.source_dir, (args.case,) if args.case else BUILD_IDS, model)
        save(output, result)
    except (OSError, ValueError, SqlglotError, DeepSeekError) as exc:
        parser.exit(2, f"{exc}\n")
    count = sum(len(case["sql_blocks"]) for case in result["cases"].values())
    print(f"{len(result['cases'])} 份来源、{count} 段 SQL，已写入 {output}")


if __name__ == "__main__":
    main()
