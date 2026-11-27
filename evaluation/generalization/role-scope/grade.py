"""Score the two frozen arms from saved, fingerprinted adjudication."""
import sys
from pathlib import Path

from collect import HERE, read, save, spec

sys.path.insert(0, str(HERE.parents[2]))
from evaluation.judge import grade_batch, packet_fingerprint


def grade(arm):
    frozen = read(HERE / "freeze.json")
    assert frozen == spec()
    packets = read(HERE / (arm + ".json"))["rows"]
    reviews = read(HERE / (arm + "-review.json"))
    assert set(packets) == set(reviews) == set(frozen["text"])
    marks = {}
    for key, row in packets.items():
        p = row["packet"]
        assert reviews[key]["prediction_sha256"] == packet_fingerprint(p)
        if p:
            assert p["request"]["text"] == frozen["text"][key]
            assert p["match_trace"]["case_ids"] == [] and p["match_trace"]["planning_mode"] == "rules_only"
        if key.isdecimal():
            continue
        checks = reviews[key]["checks"]
        assert len(checks) == 3 and all(s in (0,0.5,1) and why for s,why in checks)
        if not p or (p["status"] != "ready_for_match" and key != "C"):
            assert all(s==0 for s,_ in checks)
        marks[key] = sum(s for s,_ in checks)
    historical = grade_batch({k:row["packet"] for k,row in packets.items() if k.isdecimal()},
                             {k:v for k,v in reviews.items() if k.isdecimal()})
    new = {"points":marks,"checks":12,"total":sum(marks.values()),"percent":100*sum(marks.values())/12}
    report = {"historical":historical,"new":new}
    save(HERE / (arm + "-scores.json"),report)
    print(arm, historical["macro_percent"],new)
    return report


if __name__ == "__main__":
    grade(sys.argv[1])
