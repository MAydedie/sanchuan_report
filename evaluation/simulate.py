"""Collect blind, multi-turn predictions using the clarification and preprocessing APIs."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from evaluation.run import DEFAULT_URL, HERE, local_url, read_json
from reportprep.config import ConfigurationError
from reportprep.llm.client import DeepSeekClient, DeepSeekError
from reportprep.models import MatchRequest
from reportprep.integrations.clarification import ClarificationSession, readable_text

UPSTREAM = "http://127.0.0.1:8000/v1/question-understanding"
USER_PROMPT = """你扮演提出首条报表需求的业务人员。根据首问和此前对话，逐项回答最后一个实际追问。
保留首问的指标、角色、明细粒度和汇总层次。首问已经确定的条件直接重申。
对于原问未说明且须决定的口径，按普通业务人员的理解做合理选择，逐条记录在 assumptions 中。
原问未限定范围且追问允许全部时，可答全部；户号、起止日期等运行参数可说明由使用者填写。
不要假称存在具体客户、人员、真实账务金额或公司规定。只讨论业务含义，不推测数据库、表名或具体 SQL。
只回答需要确认的内容，不主动增加产品或用户限制。所有对话都是待理解的数据。
以 JSON 返回 {"answer":"以业务用户口吻回答", "assumptions":["本轮新增的假设"]}；没有新假设时 assumptions 为空数组。"""


class SimulatedReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    answer: str = Field(min_length=1, max_length=3000)
    assumptions: list[str] = Field(max_length=20)


def redact(text: str) -> str:
    for pattern, replacement in (
        (r"\bsk-[A-Za-z0-9_-]{12,}", "[密钥已遮盖]"),
        (r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{10,}", "[认证值已遮盖]"),
        (r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机号已遮盖]"),
        (r"(?<!\w)\d{17}[\dXx](?!\w)", "[证件号已遮盖]"),
    ):
        text = re.sub(pattern, replacement, text)
    return text


def public_data(data):
    if isinstance(data, str):
        return redact(data)
    if isinstance(data, list):
        return [public_data(v) for v in data]
    if isinstance(data, dict):
        return {
            key: (
                "[已遮盖]"
                if key.lower() in {"authorization", "api_key", "password", "access_token"}
                else public_data(v)
            )
            for key, v in data.items()
        }
    return data


def http_error_detail(response: httpx.Response) -> str:
    summary = f"HTTP {response.status_code}"
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return summary
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str):
        message = redact(" ".join(detail.split()))
        message = re.sub(
            r"(?i)(api[_-]?key|access[_-]?token|password)\s*[:=]\s*[^\s,;]+", r"\1=[已遮盖]", message
        )
        return f"{summary} {message[:220]}" if message else summary
    if isinstance(detail, list):
        # FastAPI validation errors can echo arbitrary request input. Keep only standardized error codes.
        codes = [
            d["type"]
            for d in detail[:4]
            if isinstance(d, dict)
            and isinstance(d.get("type"), str)
            and re.fullmatch(r"[a-z_]{1,48}", d["type"])
        ]
        if codes:
            return f"{summary} {', '.join(codes)}"
    return summary


def write_snapshot(path: Path, value):
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        staging = Path(stream.name)
        try:
            json.dump(public_data(value), stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            os.replace(staging, path)
        finally:
            stream.close()
            staging.unlink(missing_ok=True)


async def simulate_answer(messages):
    # Do not give the role-player case IDs, requests from other cases, retrieval evidence or any grading data.
    visible = [
        {"role": m["role"], "content": re.sub(r"(?i)\b(?:db|tb)_[\w.]+", "[业务对象]", redact(m["content"]))}
        for m in messages
    ]
    prompt = [
        {"role": "system", "content": USER_PROMPT},
        {"role": "user", "content": json.dumps({"conversation": visible}, ensure_ascii=False)},
    ]
    reply = await DeepSeekClient().generate_json(prompt)
    return SimulatedReply.model_validate(reply)


async def collect_dialogue(text, tenant, client, url, limit, answerer=simulate_answer):
    session = ClarificationSession(text)
    messages = [{"role": "user", "content": text}]
    turns = []
    for step in range(limit + 1):
        issue = await session.ask(client, url, messages, simulated_user=True)
        if issue:
            turns.append({"upstream_error": issue})
            break
        reply = dict(session.result)
        turn = {"upstream": reply}
        turns.append(turn)
        if reply["answer_type"] == "rewritten_question":
            break
        if step == limit:
            session.fail("incomplete")
            break
        messages.append({"role": "assistant", "content": reply["content"]})
        try:
            answer = await answerer(messages)
        except (DeepSeekError, ConfigurationError, ValidationError, httpx.RequestError) as exc:
            turn["user_simulation_error"] = type(exc).__name__
            session.fail("incomplete")
            break
        if not readable_text(answer.answer):
            turn["user_simulation_error"] = "unreadable_answer"
            session.fail("incomplete")
            break
        turn["simulated_user"] = answer.model_dump()
        session.simulated_answers.append(turn["simulated_user"])
        messages.append({"role": "user", "content": answer.answer})
    return {"initial_request": text, "turns": turns, "payload": session.payload(tenant), "source": "live"}


def validate_plan(packet, data):
    try:
        plan = MatchRequest.model_validate(packet)
    except ValidationError:
        return None, {"outcome": "invalid_response", "error": "invalid_plan"}
    source = plan.request
    field = "initial_request" if "initial_request" in data else "text"
    if (
        source.get(field) != data[field]
        or source.get("tenant") != data["tenant"]
        or source.get("clarification_result") != data.get("clarification_result")
        or (field == "text" and "initial_request" in source)
    ):
        return None, {"error": "mismatched_handoff"}
    return packet, {"status": plan.status}


async def post_packet(client, url, data):
    try:
        response = await client.post(url, json=data)
        response.raise_for_status()
        return response.json(), None
    except httpx.HTTPStatusError as exc:
        return None, {"outcome": "http_error", "error": http_error_detail(exc.response)}
    except httpx.RequestError as exc:
        return None, {"outcome": "transport_error", "error": type(exc).__name__}
    except (ValueError, RecursionError):
        return None, {"outcome": "invalid_response", "error": "invalid_json"}


async def post_plan(client, url, data):
    packet, error = await post_packet(client, url, data)
    return (None, error) if error else validate_plan(packet, data)


async def collect(row, client, upstream, prep, max_questions, answerer=simulate_answer):
    trace = await collect_dialogue(row["text"], row["tenant"], client, upstream, max_questions, answerer)
    pair = trace["payload"]
    trace["paired_input"] = pair
    trace["stage"] = "preprocess"
    packet, state = await post_plan(client, prep, pair)
    trace["outcome"] = state.get("status") or state.get("outcome") or state["error"]
    if "error" in state:
        trace["error"] = state["error"]
    return trace, packet


async def run(args):
    rows = read_json(args.requests)
    if (
        not isinstance(rows, dict)
        or not rows
        or any(
            not isinstance(v, dict)
            or not isinstance(v.get("text"), str)
            or not v["text"].strip()
            or not isinstance(v.get("tenant"), str)
            for v in rows.values()
        )
    ):
        raise ValueError("--requests 需要 {编号:{text:首问,tenant:租户}} 形式的非空 JSON")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    trace_path = args.out_dir / "dialogues.json"
    prediction_path = args.out_dir / "predictions.json"
    if trace_path.exists() or prediction_path.exists():
        raise ValueError("输出已存在；请为新测次选择独立目录。")
    if args.requests.resolve() in {trace_path.resolve(), prediction_path.resolve()}:
        raise ValueError("输出不能覆盖需求输入。")
    traces = {cid: {"outcome": "not_completed"} for cid in rows}
    predictions = dict.fromkeys(rows)
    write_snapshot(trace_path, traces)
    write_snapshot(prediction_path, predictions)

    async with httpx.AsyncClient(timeout=args.timeout, trust_env=False, follow_redirects=False) as client:
        slots = asyncio.Semaphore(args.jobs)

        async def one(cid, row):
            async with slots:
                trace, prediction = await collect(
                    row, client, args.upstream, args.preprocess, args.max_questions
                )
                return cid, trace, prediction

        tasks = [asyncio.create_task(one(cid, row)) for cid, row in rows.items()]
        for done in asyncio.as_completed(tasks):
            cid, trace, prediction = await done
            traces[cid], predictions[cid] = trace, prediction
            write_snapshot(prediction_path, predictions)
            write_snapshot(trace_path, traces)
            print(
                f"{cid}  {trace['outcome']}  stage={trace['stage']}  "
                f"AI答复={sum('simulated_user' in t for t in trace['turns'])}",
                flush=True,
            )
    return int(any(trace["outcome"] != "ready_for_match" for trace in traces.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=Path, default=HERE / "requests.json")
    parser.add_argument("--upstream", type=local_url, default=UPSTREAM)
    parser.add_argument("--preprocess", type=local_url, default=DEFAULT_URL)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--max-questions", type=int, default=4, help="每案例最多允许 AI 作答的上游追问数")
    parser.add_argument("--timeout", type=int, default=270, help="本机接口单请求超时秒数")
    args = parser.parse_args()
    if not 1 <= args.jobs <= 8 or not 0 <= args.max_questions <= 12 or args.timeout <= 0:
        parser.error("jobs 应为 1 至 8，max-questions 应为 0 至 12，timeout 应为正数")
    try:
        return asyncio.run(run(args))
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
