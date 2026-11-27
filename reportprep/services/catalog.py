"""Scope retrieval to approved case snapshots and their grounded extraction artifacts."""

import json
import math
import re
from collections import Counter
from pathlib import Path

from .known_cases import index_reviewed_requests, reviewed_request_key


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def normalize(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def bigrams(s: str) -> set[str]:
    return {s[i : i + 2] for i in range(len(s) - 1)}


def base_title(s: str) -> str:
    return normalize(re.sub(r"（[^）]*）", "", s).replace("-赤峰", "").replace("【赤峰】", ""))


class Catalog:
    def __init__(self, path: Path):
        self.directory = path.parent
        self.data = read_json(path)
        self.cases = {c["id"]: c for c in self.data["cases"]}
        self._exact_requests = index_reviewed_requests(self.cases)
        self.negatives = {c["id"]: c for c in self.data.get("negative_cases", [])}
        self.default_db = self.data["context"]["default_database"]
        self.allowed = {self.default_db, self.data["context"]["person_org_database"]}
        artifact = self.directory / "extraction_evidence.json"
        self.extracted = read_json(artifact)["cases"] if artifact.is_file() else {}
        self.features = {}
        frequencies = Counter()
        for cid, case in self.cases.items():
            phrases = [case["title"], case["request"], *case["retrieval_concepts"]]
            # Source words can enrich recall. Holdouts cannot enter through the evidence file.
            mentions = self.extracted.get(cid, {}).get("mentions", [])
            phrases.extend(m["text"] for m in mentions if m.get("text"))
            bag = set().union(*(bigrams(normalize(p)) for p in phrases))
            self.features[cid] = bag
            frequencies.update(bag)
        self.weights = {t: math.log((len(self.cases) + 1) / (n + 0.5)) for t, n in frequencies.items()}

    def exact_case(self, text: str) -> str | None:
        return self._exact_requests.get(reviewed_request_key(text))

    def search(self, query: str):
        text = normalize(query)
        terms = bigrams(text)
        scores = []
        for cid, bag in self.features.items():
            overlap = terms & bag
            score = sum(self.weights[t] for t in overlap) / max(1, len(terms)) ** 0.5
            case = self.cases[cid]
            for phrase in case["retrieval_concepts"]:
                word = normalize(phrase)
                if word and word in text:
                    score += sum(self.weights.get(t, 0) for t in bigrams(word)) / max(1, len(word) - 1)
            title = base_title(case["title"])
            if title and title in text:
                score += 5
            if score >= 1:
                scores.append((score, cid))
        scores.sort(key=lambda x: (-x[0], x[1]))
        cutoff = scores[0][0] * 0.32 if scores else 0
        return [cid for score, cid in scores[:3] if score >= cutoff]

    def negative(self, request):
        for record in self.negatives.values():
            name = base_title(record["title"])
            if name in normalize(request.text) or (
                not request.clarification_result and name == base_title(request.report_name or "")
            ):
                return record
        return None

    def is_explicit_negative(self, request, case):
        name = base_title(case["title"])
        return name == base_title(request.text) or (
            not request.clarification_result and name == base_title(request.report_name or "")
        )

    def supporting_rules(self, ids):
        selected = set(ids)
        return [r for r in self.data["rules"] if any(e["case"] in selected for e in r["evidence"])]

    def tables(self, cid):
        case = self.cases[cid]
        result = set()
        for b in case["sql_blocks"]:
            if "未用" not in b["role"]:
                result.update(b["tables"])
        return sorted(result)

    def context(self, cid):
        case = self.cases[cid]
        extracted = self.extracted.get(cid, {})
        # Send labels, identifier-level evidence and reviewed methods. Keep rows and raw SQL local.
        blocks = [
            {
                "role": b.get("role"),
                "tables": b.get("tables", []),
                "line": b.get("start_line"),
                "join_targets": [
                    {"kind": j.get("kind"), "target_source": j.get("target_source")}
                    for j in b.get("joins", [])[:12]
                    if isinstance(j, dict)
                ],
                "operation_kinds": [
                    o if isinstance(o, str) else o.get("kind", o.get("op"))
                    for o in b.get("operations", [])
                    if isinstance(o, (str, dict))
                ][:20],
            }
            for b in extracted.get("sql_blocks", [])
            if b.get("role") != "unused"
        ]
        return {
            "id": cid,
            "title": case["title"],
            "request": case["request"],
            "grain": case["grain"],
            "tables": self.tables(cid),
            "entry_tables": case["entry_tables"],
            "joins": {f"{cid}:j{i}": r for i, r in enumerate(case["relation_hints"])},
            "operations": {f"{cid}:o{i}": o for i, o in enumerate(case["operations"])},
            "scope_notes": case["scope_notes"],
            "reasoning_step_titles": [
                {"order": step["order"], "title": step["title"], "line": step["line"]}
                for step in extracted.get("reasoning_steps", [])
            ],
            "reasoning_notes": [
                {"text": note["text"], "line": note["line"]} for note in extracted.get("reasoning_notes", [])
            ],
            "sql_evidence": blocks,
            "mentions": [
                {"kind": m.get("kind"), "text": m["text"][:80], "line": m.get("line")}
                for m in extracted.get("mentions", [])[:18]
                if m.get("text")
            ],
        }
