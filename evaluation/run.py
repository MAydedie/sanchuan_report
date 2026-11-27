"""Run the three Chifeng holdouts against a local API, or grade saved responses."""

from __future__ import annotations

import argparse
import ipaddress
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from jsonschema import Draft7Validator

HERE = Path(__file__).resolve().parent
DEFAULT_URL = "http://127.0.0.1:8791/v1/preprocess"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def local_url(value: str) -> str:
    url = urlsplit(value)
    host = url.hostname or ""
    if host != "localhost":
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise argparse.ArgumentTypeError("目标必须是本机回环地址")
    if url.scheme not in {"http", "https"} or url.username or url.password or url.query or url.fragment:
        raise argparse.ArgumentTypeError("本机地址格式无效")
    return value


def get_predictions(url, requests):
    packets, errors = {}, {}
    with httpx.Client(timeout=180, trust_env=False, follow_redirects=False) as client:
        for cid, request in requests.items():
            # Send the clarified text and public tenant context only. IDs stay in the runner.
            packets[cid] = None
            try:
                r = client.post(url, json={"text": request["text"], "tenant": request["tenant"]})
                if r.is_success:
                    packets[cid] = r.json()
                else:
                    errors[cid] = f"HTTP {r.status_code}"
            except httpx.RequestError as exc:
                errors[cid] = type(exc).__name__
            except ValueError:
                errors[cid] = "响应 JSON 无效"
    return packets, errors


def grade(request, reference, packet, validator):
    if packet is None:
        return {"state": "no_prediction", "reason": "未收到预测"}
    if not validator.is_valid(packet):
        return {"state": "no_prediction", "reason": "结果未通过交接协议校验"}
    returned_request = packet["request"]
    initial = returned_request.get("initial_request", returned_request.get("text"))
    if returned_request.get("tenant") != request["tenant"] or initial != request["text"]:
        return {"state": "no_prediction", "reason": "响应中的原始需求或租户不对应"}
    expected_dbs = set(reference["required_databases"])
    result_dbs = set(returned_request["result_databases"])
    selected = set()
    for hint in packet["graph_hints"]["tables"]:
        if "下拉" in hint["use"] or "选项" in hint["use"]:
            continue
        props = hint["selector"]["properties"]
        selected.add(f"{props['database']}.{props['table']}")
    required = set(reference["required_result_tables"])
    historical = set(reference["historical_result_tables"])
    databases_exact = result_dbs == expected_dbs
    ready = packet["status"] == "ready_for_match"
    return {
        "state": "scored",
        "prediction_status": packet["status"],
        "machine_pass": ready and databases_exact and required <= selected,
        "database_set_exact": databases_exact,
        "predicted_databases": sorted(result_dbs),
        "required_tables_hit": sorted(required & selected),
        "required_tables_missing": sorted(required - selected),
        "missing_historical_tables": sorted(historical - selected),
        "other_candidates": sorted(selected - historical),
        "manual_review": {
            "state": "pending",
            "expected_grain": reference["grain"],
            "expected_relations": reference["relations"],
            "expected_operations": reference["operations"],
            "check_against": reference["anti_matches"],
            "predicted_joins": packet["graph_hints"]["joins"],
            "predicted_semantics": packet["semantics"],
            "open_items": packet["open_items"],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--url", type=local_url, default=DEFAULT_URL, help="本机预处理接口")
    src.add_argument("--predictions", type=Path, help="按案例编号保存的 API 响应 JSON")
    parser.add_argument("--save-predictions", type=Path, help="保存当前批次原始响应")
    parser.add_argument("--output", type=Path, help="保存机器分项及人工核对材料")
    args = parser.parse_args()
    if args.predictions and args.save_predictions:
        parser.error("--save-predictions 用于采集本机 API 响应")
    # Preserve both holdout inputs and the answer key when exporting results.
    protected = {(HERE / n).resolve() for n in ("requests.json", "reference.json")}
    if args.predictions:
        protected.add(args.predictions.resolve())
    paths = [p.resolve() for p in (args.save_predictions, args.output) if p]
    if protected.intersection(paths) or len(paths) != len(set(paths)):
        parser.error("输出文件需要与输入、参考答案以及其他输出使用不同路径")
    requests = read_json(HERE / "requests.json")
    if args.predictions:
        try:
            packets, errors = read_json(args.predictions), {}
        except (OSError, ValueError) as exc:
            parser.error(f"预测文件读取失败（{type(exc).__name__}）")
        if not isinstance(packets, dict) or set(packets) - set(requests):
            parser.error("预测文件应为案例编号映射的 JSON 对象")
    else:
        packets, errors = get_predictions(args.url, requests)
        if args.save_predictions:
            write_json(args.save_predictions, packets)
    # Load the gold after prediction collection finishes.
    refs = read_json(HERE / "reference.json")
    validator = Draft7Validator(read_json(HERE.parent / "data/contracts/match-request.schema.json"))
    rows = {}
    for cid, request in requests.items():
        rows[cid] = grade(request, refs[cid], packets.get(cid), validator)
        if cid in errors:
            rows[cid]["reason"] = errors[cid]
    scored = sum(row["state"] == "scored" for row in rows.values())
    passed = sum(row.get("machine_pass", False) for row in rows.values())
    for cid, row in rows.items():
        if row["state"] == "no_prediction":
            print(f"{cid}  无可用预测  {row['reason']}")
        else:
            print(
                f"{cid}  {row['prediction_status']}  库名完全匹配={row['database_set_exact']}  必要表缺失={row['required_tables_missing']}  关系和运算待人工复核"
            )
    print(f"共 {len(rows)} 例，有效预测 {scored} 例，机器项通过 {passed} 例，最终人工通过数未评定。")
    if args.output:
        write_json(
            args.output,
            {
                "total_cases": len(rows),
                "valid_predictions": scored,
                "machine_pass": passed,
                "manual_final_pass": None,
                "cases": rows,
            },
        )
    if scored != len(rows):
        return 2
    return int(passed != scored)


if __name__ == "__main__":
    raise SystemExit(main())
