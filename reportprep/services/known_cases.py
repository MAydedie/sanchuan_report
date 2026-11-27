"""Match an entire reviewed requirement without normalizing business literals or operators."""

import re


_QUOTED = re.compile(r'''(`[^`]*`|"[^"]*"|'[^']*'|“[^”]*”|「[^」]*」|‘[^’]*’)''')
_HAN = r"[\u3400-\u9fff]"


def reviewed_request_key(text: str) -> str:
    # Leave quoted data values, signs, punctuation, case and identifier boundaries intact.
    parts = _QUOTED.split(text.strip().removesuffix("。").rstrip())
    for index in range(0, len(parts), 2):
        segment = re.sub(r"\s+", " ", parts[index])
        segment = re.sub(r" *([、，；：。]) *", r"\1", segment)
        parts[index] = re.sub(rf"(?<={_HAN}) (?={_HAN})", "", segment)
    return "".join(parts)


def index_reviewed_requests(cases: dict[str, dict]) -> dict[str, str | None]:
    index = {}
    for case_id, case in cases.items():
        key = reviewed_request_key(case["request"])
        if key:
            index[key] = case_id if key not in index else None
    return index
