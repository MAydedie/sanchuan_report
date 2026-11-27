"""按冻结的五题口径逐项审核实际交接，并与恢复轮同题结果并列。"""
from hashlib import sha256
from pathlib import Path

from jsonschema import validate

from evaluation.generalization.collect import BASE, HERE, read, save
from evaluation.generalization.score import DIMS, audit_checks
from evaluation.judge import packet_fingerprint, set_score
from evaluation.score_training import graph_elements, load_sources


def main():
    folder = Path(__file__).resolve().parent
    frozen = read(folder / "inputs.json")
    batch = read(folder / "predictions.json")
    reviews = read(folder / "reviews.json")
    archived = read(HERE / "run-restored/rules-scores.json")
    spec = read(HERE.parent / "training_oracle.json")["04"]
    schema = read(HERE.parents[1] / "data/contracts/match-request.schema.json")
    for source in (BASE / "requests.json", HERE / "challenge.json", HERE / "protocol.md", HERE.parent / "training_oracle.json"):
        assert sha256(source.read_bytes()).hexdigest() == frozen["source_sha256"][source.name]
    assert batch["mode"] == frozen["mode"] and batch["endpoint"] + "/v1/preprocess" == frozen["endpoint"]
    assert set(batch["rows"]) == set(frozen["inputs"])
    result = {}
    for key, question in frozen["inputs"].items():
        row = batch["rows"][key]
        packet = row.get("packet")
        if packet:
            validate(packet, schema)
            assert packet["request"]["text"] == question["text"] and packet["request"]["tenant"] == "851315"
            assert packet["match_trace"]["planning_mode"] == "rules_only" and packet["match_trace"]["case_ids"] == []
        status = packet and packet["status"]
        entry = {"status": status, "http": row.get("http"), "prediction_sha256": packet_fingerprint(packet) if packet else None}
        result[key] = entry
        if key == "19":
            entry["previous"] = archived["19"]
            entry["passed"] = bool(status == "needs_source" and not packet["graph_hints"]["tables"] and not packet["semantics"]["steps"])
            continue
        entry["previous"] = archived["known"]["cases"][key]["scores"] if key == "04" else archived["novel"]["cases"][key]["score"]
        if status != "ready_for_match":
            entry["scores"] = {d: 0 for d in DIMS} if key == "04" else {"business_checks": 0}
            entry["open_items"] = (packet or {}).get("open_items", [])
            continue
        review = reviews[key]
        assert review["prediction_sha256"] == entry["prediction_sha256"]
        if key == "04":
            blocks, _ = load_sources(key, spec)
            expected = {t for b in blocks for t in b["tables"]}
            actual, _ = graph_elements(packet)
            entry["details"] = {
                "databases": set_score({t.split(".")[0] for t in expected}, packet["request"]["result_databases"]),
                "tables": set_score(expected, actual),
            }
            for dimension in ("relations", "calculations"):
                entry["details"][dimension] = audit_checks(question["checks"][dimension], review[dimension], review.get("extras", {}).get(dimension, []))
            entry["scores"] = {d: entry["details"][d]["score"] for d in DIMS}
        else:
            entry["details"] = audit_checks(question["checks"], review["checks"], [])
            entry["scores"] = {"business_checks": entry["details"]["score"]}
    save(folder / "scores.json", result)


if __name__ == "__main__":
    main()
