"""Send the selected ReportPrep plan to the local graph SQL CLI."""

import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess

from reportprep.models import MatchRequest, PreprocessRequest


PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_GENERATOR = (
    PROJECT.parents[1] / "sql生成器" / "database-sql-backend-source-20261124" / "database-sql-backend-source"
)


def encode_plan(plan: MatchRequest, request: PreprocessRequest | None = None) -> bytes:
    # The winning channel is already at the root. Nested nulls, ordered steps,
    # citations, unresolved choices and extension fields belong to this plan.
    selected = plan.model_dump(mode="json", exclude={"channels", "$schema"})
    if request is not None:
        scope = selected["request"]
        if request.report_name:
            scope["report_name"] = request.report_name
        if request.parameters:
            scope["supplied_parameters"] = request.parameters
        known = request.known_values.model_dump(exclude_none=True)
        if known:
            scope["known_values"] = known
    data = json.dumps(selected, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return gzip.compress(data, compresslevel=6, mtime=0)


def generate_sql(plan: MatchRequest, request: PreprocessRequest) -> dict:
    home = Path(os.environ.get("REPORTPREP_SQL_HOME") or DEFAULT_GENERATOR).resolve()
    cli = home / "bin" / "sql.cjs"
    bundled = home / "runtime" / "node" / ("node.exe" if os.name == "nt" else "node")
    node = str(bundled) if bundled.is_file() else shutil.which("node")
    if not node or not cli.is_file():
        return {"status": "error", "message": "找不到 SQL 生成器或 Node，请检查 REPORTPREP_SQL_HOME。", "executed": False}
    args = [node, str(cli), "ask", "--reportprep", "-", "--json"]
    if dataset := os.environ.get("REPORTPREP_SQL_DATASET"):
        args.extend(["--dataset", dataset])
    try:
        result = subprocess.run(args, cwd=home, input=encode_plan(plan, request), capture_output=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        answer = json.loads(result.stdout)
    except (OSError, ValueError) as exc:
        return {"status": "error", "message": f"SQL 生成器未返回可读取的结果（{type(exc).__name__}）。", "executed": False}
    statuses = {0: "ready", 1: "error", 2: "needs_clarification", 3: "insufficient_evidence"}
    if not isinstance(answer, dict) or answer.get("status") != statuses.get(result.returncode) or answer.get("executed") is not False:
        return {"status": "error", "message": "SQL 生成器的退出状态与响应不一致。", "executed": False}
    return answer
