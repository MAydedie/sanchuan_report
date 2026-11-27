"""Retrieve independently scoped, source-backed facts without loading a report template."""

import json
import re
from pathlib import Path

# Split only explicit exclusions from the wording used to retrieve rules. Negative
# values in a metric ("欠费", "不含税") are legitimate business concepts.
_EXCLUDED = re.compile(
    r"(?:无需|不需要|不要|不再|不查|不看|不按|不用|不展示|不统计|不包含|不考虑|排除|不是)([^，。；;、\n]{1,45}?)(?=而是|改为|改成|只按|仅按|只看|只要|[，。；;、\n]|$)"
)
_RATE = re.compile(
    r"(?:手续费|工本费|费率|单价|改收|改为|改成|调为|每(?:笔|条|次|张))[^，。；;\n]{0,10}?(?:[零一二三四五六七八九十百\d.]+\s*(?:元|块|%|％)|(?:百分之|千分之)[零一二三四五六七八九十百\d.]+)"
)


class RuleLibrary:
    def __init__(self, path: Path | str):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        self.default_db = data["default_database"]
        self.allowed = set(data["allowed_databases"])
        self.guards = data["guards"]
        self.rules = {row["id"]: row for row in data["rules"]}
        if len(self.rules) != len(data["rules"]):
            raise ValueError("重复的原子规则 ID")
        self.patterns = {tag: re.compile(pattern, re.I) for tag, pattern in data["concept_patterns"].items()}

    def search(self, text: str, tables=(), limit: int = 24) -> list[dict]:
        """All concept groups must match; a previously recalled table only breaks ties."""
        if limit <= 0:
            return []
        # Mask excluded phrases with equal-length spaces to preserve source offsets.
        positive = _EXCLUDED.sub(lambda m: " " * len(m[0]), text)
        concepts = {name: m for name, regex in self.patterns.items() if (m := regex.search(positive))}
        physical = set(tables)
        ranked = []
        for atom in self.rules.values():
            groups = atom["requirements"]
            if any(not (set(group) & concepts.keys()) for group in groups):
                continue
            if any(tag in concepts for tag in atom["excludes"]):
                continue
            if atom.get("historical_rate") and _RATE.search(text):
                # The caller's numeric parameter always needs handling as a new rule.
                continue
            hits = [concepts[tag] for group in groups for tag in group if tag in concepts]
            terms = list(dict.fromkeys(m[0] for m in hits))
            overlap = len(physical.intersection(atom["tables"]))
            # Scoped relations and measures should survive alongside their entry anchors.
            score = (len(groups), min(overlap, 2), atom.get("priority", 0), len(set(terms)))
            ranked.append((score, {**atom, "match_terms": terms}))
        ranked.sort(key=lambda pair: pair[1]["id"])
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [atom for _, atom in ranked[:limit]]
