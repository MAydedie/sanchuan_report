"""Paired endpoint evaluation. Split phases permit collecting real clarification before deployment."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import httpx

from evaluation.run import DEFAULT_URL, HERE, local_url, read_json
from evaluation.simulate import (
    UPSTREAM,
    collect_dialogue,
    post_packet,
    post_plan,
    public_data,
    validate_plan,
    write_snapshot,
)
from reportprep.integrations.clarification import ClarificationSession, readable_text


def restore_frozen(trace, text, tenant):
    stored = trace.get("payload", trace.get("paired_input", {}))
    if trace.get("initial_request") != text or stored.get("tenant", tenant) != tenant:
        raise ValueError("冻结对话与首问或租户不一致")
    turns = trace.get("turns", [])
    confirmed = [answer for answer in stored.get("confirmed_answers", []) if readable_text(answer)]
    if "simulated_answers" not in stored:
        # Older simulation archives placed role-play answers in the confirmation list.
        for turn in turns:
            answer = turn.get("simulated_user", {}).get("answer")
            if answer in confirmed:
                confirmed.remove(answer)
    session = ClarificationSession(
        text,
        last_valid_rewrite=stored.get("last_valid_rewrite"),
        confirmed_answers=confirmed,
        last_valid_answer_count=stored.get("last_valid_answer_count"),
    )
    for turn in turns:
        if "upstream" in turn:
            session.accept(turn["upstream"])
        if issue := turn.get("upstream_error"):
            session.fail(
                "invalid" if issue.get("reason", "").startswith("upstream_invalid") else "unavailable"
            )
        if turn.get("user_simulation_error"):
            session.fail("incomplete")
        simulated = turn.get("simulated_user")
        if simulated and readable_text(simulated.get("answer")):
            session.simulated_answers.append(
                {"answer": simulated["answer"], "assumptions": simulated["assumptions"]}
            )
    old_state = stored.get("clarification_state")
    if old_state is None and trace.get("stage") == "clarification":
        old_state = {
            "http_error": "unavailable",
            "transport_error": "unavailable",
            "invalid_response": "invalid",
            "clarification_limit": "incomplete",
        }.get(trace.get("outcome"))
    if old_state in ("unavailable", "invalid", "incomplete"):
        session.fail(old_state)
    elif not session.state and not session.result:
        session.fail("unavailable")
    elif session.result and session.result["answer_type"] != "rewritten_question":
        session.fail("incomplete")
    return {"initial_request": text, "turns": turns, "payload": session.payload(tenant), "source": "frozen"}


async def paired_prediction(client, url, raw, pair):
    """The server computes a single raw plan and reuses it internally for the paired arm."""
    response, error = await post_packet(client, url.rstrip("/") + "/compare", pair)
    if not error and (not isinstance(response, dict) or not {"without", "with"}.issubset(response)):
        error = {"outcome": "invalid_response", "error": "missing_paired_result"}
    if error:
        return {"without": (None, error), "with": (None, error)}
    return {
        arm: (
            validate_plan(response[arm], data)
            if response[arm] is not None
            else (None, {"error": "no_prediction"})
        )
        for arm, data in (("without", raw), ("with", pair))
    }


async def run(args):
    rows = read_json(args.requests)
    if (
        not isinstance(rows, dict)
        or not rows
        or not all(
            isinstance(row, dict)
            and isinstance(row.get("text"), str)
            and row["text"].strip()
            and isinstance(row.get("tenant"), str)
            for row in rows.values()
        )
    ):
        raise ValueError("请求文件须按案例编号映射到 text 和 tenant")
    folder = args.out_dir
    folder.mkdir(parents=True, exist_ok=True)
    trace_path = folder / "dialogues.json"
    paths = {arm: folder / arm / "predictions.json" for arm in ("without", "with")}
    collect = args.stage in ("clarify", "all")
    predict = args.stage in ("predict", "all")
    if (collect and trace_path.exists()) or (predict and any(p.exists() for p in paths.values())):
        raise ValueError("本轮输出已存在，请选择新目录。")
    manifest = folder / "requests.json"
    if not manifest.exists():
        write_snapshot(manifest, rows)
    elif manifest.resolve() != args.requests.resolve() and read_json(manifest) != public_data(rows):
        raise ValueError("该目录已关联另一批首问。")
    slots = asyncio.Semaphore(args.jobs)
    async with httpx.AsyncClient(timeout=args.timeout, trust_env=False, follow_redirects=False) as client:
        if collect:
            frozen = read_json(args.frozen_dialogues) if args.frozen_dialogues else None

            async def one(cid, row):
                async with slots:
                    if frozen is not None:
                        return cid, restore_frozen(frozen[cid], row["text"], row["tenant"])
                    return cid, await collect_dialogue(
                        row["text"], row["tenant"], client, args.upstream, args.max_questions
                    )

            traces = {}
            for done in asyncio.as_completed([asyncio.create_task(one(k, v)) for k, v in rows.items()]):
                cid, trace = await done
                traces[cid] = trace
                write_snapshot(trace_path, traces)
                print(cid, "clarify", trace["payload"].get("clarification_state", "rewritten"), flush=True)
        if not predict:
            return
        traces = read_json(trace_path)
        if set(traces) != set(rows) or any(
            traces[k]["payload"]["initial_request"] != row["text"]
            or traces[k]["payload"]["tenant"] != row["tenant"]
            for k, row in rows.items()
        ):
            raise ValueError("实验组的已采集首问和租户与对照组不一致。")
        for p in paths.values():
            p.parent.mkdir(parents=True, exist_ok=True)
        outcomes = {}
        packets = {arm: {} for arm in paths}

        async def both(cid, row):
            async with slots:
                raw = {"text": row["text"], "tenant": row["tenant"]}
                pair = traces[cid]["payload"]
                if args.paired_sample:
                    return cid, await paired_prediction(client, args.preprocess, raw, pair)
                plain = await post_plan(client, args.preprocess, raw)
                paired = await post_plan(client, args.preprocess, pair)
                return cid, {"without": plain, "with": paired}

        for done in asyncio.as_completed([asyncio.create_task(both(k, v)) for k, v in rows.items()]):
            cid, result = await done
            outcomes[cid] = {}
            for arm, (packet, state) in result.items():
                packets[arm][cid] = packet
                outcomes[cid][arm] = state
                write_snapshot(paths[arm], packets[arm])
            write_snapshot(folder / "outcomes.json", outcomes)
            print(cid, outcomes[cid], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=Path, default=HERE / "requests.json")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--stage", choices=("clarify", "predict", "all"), default="all")
    parser.add_argument("--upstream", type=local_url, default=UPSTREAM)
    parser.add_argument("--preprocess", type=local_url, default=DEFAULT_URL)
    parser.add_argument("--frozen-dialogues", type=Path)
    parser.add_argument(
        "--paired-sample", action="store_true", help="通过本地 /compare 接口复用同一次原问采样"
    )
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--max-questions", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=300)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 8 or not 0 <= args.max_questions <= 12 or not args.timeout > 0:
        parser.error("请检查并发数、追问轮数和超时")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
