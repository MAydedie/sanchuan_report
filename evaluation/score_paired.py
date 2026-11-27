"""Generate paired four-dimension scores from the two saved endpoint responses."""
import argparse
import json
from pathlib import Path

from evaluation.judge import DIMENSIONS, HERE, grade_batch, read
from evaluation.score_training import ORACLE, fingerprint, grade


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def comparison(a, b):
    def pair(first, second):
        return {"without":first, "with":second, "difference_points":{
            k:second[k] - first[k] if first[k] is not None and second[k] is not None else None
            for k in DIMENSIONS}}
    return {"macro":pair(a["macro_percent"],b["macro_percent"]), "cases":{
        cid:pair(row["scores"], b["cases"][cid]["scores"]) for cid,row in a["cases"].items()}}


def verify_shared_original(plain, dual):
    for cid, control in plain.items():
        packet = dual[cid]
        if control is None:
            if packet and packet.get("channels", {}).get("original", {}).get("status") != "error":
                raise ValueError(f"{cid}号原问缺失与双通道记录不一致")
            continue
        if not packet:
            raise ValueError(f"{cid}号双通道缺交接包")
        original = packet.get("channels", {}).get("original", {})
        candidate = packet if original.get("plan_ref") == "#" else original.get("plan")
        if not candidate or any(control[key] != candidate[key] for key in ("graph_hints", "semantics")):
            raise ValueError(f"{cid}号双通道原问与对照的库表、关系或计算不一致")


def clarified_diagnostic(dual, handoff_sha256):
    candidates = {}
    for cid, packet in dual.items():
        channel = (packet or {}).get("channels", {}).get("clarified", {})
        candidates[cid] = packet if channel.get("plan_ref") == "#" else channel.get("plan")
    report = grade(candidates)
    report["diagnostic"] = "单独评分实际留存的澄清候选；没有有效改写的建库案例四维计0，不影响主路径配对分数。"
    report["handoff_sha256"] = handoff_sha256
    return report


def evaluate(folder, source_dir=None, shared_original=False):
    requests = read(folder / "requests.json")
    holdout_ids = set(read(HERE / "requests.json"))
    expected = set(read(ORACLE)) | holdout_ids | {"19"}
    if requests.keys() != expected:
        raise ValueError("本实验需完整11条训练、3条留验和19号负例")
    arms, predictions = {}, {}
    for arm in ("without","with"):
        path = folder / arm
        packets = read(path / "predictions.json")
        predictions[arm] = packets
        if packets.keys() != requests.keys():
            raise ValueError(f"{arm}组尚未完成全部首问")
        reviews = read(path / "reviews.json") if (path / "reviews.json").exists() else None
        training = grade(packets)
        holdout = grade_batch({k:packets[k] for k in holdout_ids}, reviews, source_dir)
        neg = packets["19"] or {}
        negative = {"status":neg.get("status"), "pass":neg.get("status")=="needs_source" and
                    not any(neg.get("graph_hints",{}).get(k) for k in ("tables","joins")) and
                    not neg.get("semantics",{}).get("steps")}
        arms[arm] = {"training":training, "holdout":holdout, "negative":negative,
                     "predictions_sha256":fingerprint(path / "predictions.json")}
        write(path / "training-scores.json", training)
        write(path / "holdout-scores.json", holdout)
    summary = {k:comparison(arms["without"][k],arms["with"][k]) for k in ("training","holdout")}
    for label in arms:
        summary[label] = {k:arms[label][k] for k in ("negative","predictions_sha256")}
        summary[label]["usable"] = {s:arms[label][s]["usable"] for s in ("training","holdout")}
        summary[label]["training_perfect"] = arms[label]["training"]["perfect"]
    summary["manifest_sha256"] = fingerprint(folder / "requests.json")
    summary["rubric_sha256"] = fingerprint(HERE / "score_rubric.json")
    summary["training_oracle_sha256"] = fingerprint(ORACLE)
    if shared_original:
        verify_shared_original(predictions["without"], predictions["with"])
        write(folder / "clarified-only-training.json", clarified_diagnostic(
            predictions["with"], arms["with"]["predictions_sha256"]))
    summary["shared_original_sample"] = shared_original
    summary["selected"] = {cid:(packet or {}).get("channel_trace", {}).get("selected")
                           for cid, packet in predictions["with"].items()}
    method = ("两臂在 /compare 内共用一次原问采样，已逐例核对原问计划的图谱提示及计算语义。"
              if shared_original else "两臂分别调用API，原问计划独立采样。")
    summary["scope"] = (method + "两臂使用同一首问、租户和预处理器，每例等权。留验使用原冻结人工语义项。"
                        "0分可来自空结果、待澄清或结构无效。一次改写、模拟答复及三个留验案例不足以证明稳定增益。")
    write(folder / "paired-scores.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--source-dir", type=Path)
    parser.add_argument("--shared-original", action="store_true",
                        help="采样时使用 /compare 复用了原问预测，逐例核对两臂原问候选")
    args = parser.parse_args()
    out = evaluate(args.run, args.source_dir, args.shared_original)
    for split in ("training","holdout"):
        print(split, out[split]["macro"])
