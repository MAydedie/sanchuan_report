"""Local HTTP entry point for case retrieval and report preprocessing."""

from asyncio import to_thread
from functools import lru_cache
import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from reportprep import __version__
from reportprep.config import ConfigurationError, Settings, load_settings
from reportprep.llm.client import DeepSeekClient, DeepSeekError
from reportprep.integrations.sql_generator import generate_sql
from reportprep.models import MatchRequest, PreprocessRequest
from reportprep.services import InvalidPlanError, Preprocessor

PROJECT_ROOT = Path(__file__).resolve().parents[2]
app = FastAPI(
    title="ReportPrep",
    version=__version__,
    description="接收用户首问和需求澄清服务的答复，输出图谱候选、计算步骤及原文证据。",
)


@lru_cache(maxsize=1)
def _processor_for(settings: Settings, data_revision: tuple, default_mode: str) -> Preprocessor:
    return Preprocessor(PROJECT_ROOT / "data" / "knowledge.json", DeepSeekClient(settings), default_mode=default_mode)


def get_processor() -> Preprocessor:
    directory = PROJECT_ROOT / "data"
    paths = [
        directory / name
        for name in (
            "knowledge.json",
            "extraction_evidence.json",
            "schema_catalog.json",
            "schema_keys.json",
            "portable_rules.json",
            "contracts/match-request.schema.json",
        )
    ]
    revision = tuple(p.stat().st_mtime_ns if p.exists() else None for p in paths)
    return _processor_for(load_settings(), revision, os.environ.get("REPORTPREP_PLANNING_MODE", "auto"))


@app.exception_handler(ConfigurationError)
async def configuration_error(_: Request, exc: ConfigurationError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(DeepSeekError)
async def upstream_error(_: Request, exc: DeepSeekError) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content={"detail": str(exc)})


@app.exception_handler(InvalidPlanError)
async def invalid_plan(_: Request, exc: InvalidPlanError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": "模型计划未通过本地证据或结构校验。"})


@app.get("/health", summary="检查本机 API")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.post("/v1/retrieve", summary="在本地检索案例和规则")
def retrieve(request: PreprocessRequest, processor: Preprocessor = Depends(get_processor)) -> dict:
    return processor.retrieve(request)


@app.post(
    "/v1/preprocess",
    response_model=MatchRequest,
    response_model_exclude_none=True,
    summary="生成逐请求的图谱匹配和计算计划",
)
async def preprocess(request: PreprocessRequest, processor: Preprocessor = Depends(get_processor)):
    return await processor.prepare(request)


@app.post("/v1/generate-sql", summary="按选中的报表口径调用第一代图谱 SQL 生成器")
async def generate_report_sql(request: PreprocessRequest, processor: Preprocessor = Depends(get_processor)):
    plan = await processor.prepare(request)
    result = await to_thread(generate_sql, plan, request)
    return JSONResponse(status_code=502 if result["status"] == "error" else 200, content=result)


@app.post("/v1/preprocess/compare", summary="用同一次独立原问预测对照澄清前后的交接计划")
async def compare(request: PreprocessRequest, processor: Preprocessor = Depends(get_processor)):
    if request.initial_request is None:
        raise HTTPException(status_code=422, detail="对照需要 initial_request")
    original, paired = await processor.compare_channels(request)
    return {"without": original, "with": paired}
