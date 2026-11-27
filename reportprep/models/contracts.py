"""Public API and graph-handoff contracts."""

import json
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)


# Keep source passages verbatim so downstream evidence can cite the original wording.
SourceText = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=False, min_length=1, max_length=6000, pattern=r"\S")
]
PlanningMode = Literal["auto", "rules_only", "schema_only", "templates"]


class ClarificationResult(BaseModel):
    """Two-field response from the upstream question-understanding service."""

    model_config = ConfigDict(extra="forbid")
    answer_type: Literal["rewritten_question", "clarification_question"]
    content: SourceText = Field(description="上游返回的最终改写或待用户回答的追问原文")


class KnownValues(BaseModel):
    model_config = ConfigDict(extra="forbid")
    detail_count: StrictInt | None = Field(
        default=None, ge=0, description="调用方确认的去重后明细数，可供有单价依据的逐明细手续费初算。"
    )


class SimulatedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: SourceText
    assumptions: list[SourceText] = Field(default_factory=list, max_length=20)


class PreprocessRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        json_schema_extra={
            "oneOf": [
                {
                    "title": "初始需求及上游澄清结果",
                    "required": ["initial_request"],
                    "properties": {
                        "initial_request": {"type": "string"},
                    },
                },
                {
                    "title": "已有最终需求文本",
                    "required": ["text"],
                    "not": {
                        "anyOf": [{"required": ["initial_request"]}, {"required": ["clarification_result"]}]
                    },
                },
            ],
            "examples": [
                {
                    "initial_request": "把欠费户拉出来，带户号、户名和余额。",
                    "clarification_result": {
                        "answer_type": "rewritten_question",
                        "content": "查询当前账户余额小于零的用户，不限片区，展示户号、户名和账户余额。",
                    },
                },
                {
                    "initial_request": "把欠费户拉出来，带户号、户名和余额。",
                    "clarification_result": {
                        "answer_type": "clarification_question",
                        "content": "欠费按未结清账单判定，还是按账户余额低于指定金额判定？",
                    },
                },
                {
                    "text": "按赤峰补卡报表原口径，列出每次补卡的户号、户名、地址、旧卡号、用水类别、手续费、补卡时间、操作员和备注，并给出合计。",
                    "tenant": "851315",
                    "known_values": {"detail_count": 2},
                },
            ],
        },
    )
    initial_request: SourceText | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="用户首问原文。澄清失败时仍独立处理首问。",
    )
    clarification_result: ClarificationResult | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="上游最近一次回复。无可用回复时可传 null。",
    )
    last_valid_rewrite: ClarificationResult | None = Field(
        default=None, description="本次对话最近一次可用的完整改写"
    )
    clarification_state: Literal["invalid", "unavailable", "incomplete"] | None = None
    last_valid_answer_count: StrictInt | None = Field(default=None, ge=0, le=50)
    confirmed_answers: list[SourceText] | None = Field(
        default=None, max_length=50, description="用户追加答复，空列表表示没有追加答复"
    )
    simulated_answers: list[SimulatedAnswer] = Field(
        default_factory=list, max_length=50, description="AI 代答及新增假设，保留来源供图谱调用方核对"
    )
    text: SourceText = Field(
        default_factory=str,
        strict=True,
        min_length=1,
        max_length=6000,
        pattern=r"\S",
        description="兼容单独传入的最终需求。双字段模式自动取重写的 content。仍在追问时，当前文本取初始需求。",
    )
    tenant: Literal["851315"] = "851315"
    planning_mode: PlanningMode | None = Field(
        default=None,
        description="auto 对完整审定原问复现，其余需求走规则。rules_only 关闭案例检索与模板。schema_only 还关闭从训练案例提取的规则。templates 可复测历史策略。缺省使用服务端配置。",
    )
    report_name: str | None = Field(default=None, min_length=1, max_length=160)
    parameters: dict[str, str | int | float | bool | None] = Field(default_factory=dict, max_length=50)
    known_values: KnownValues = Field(default_factory=KnownValues)

    @model_validator(mode="before")
    @classmethod
    def recover_clarification(cls, values):
        if not isinstance(values, dict) or not values.get("initial_request"):
            return values
        from reportprep.integrations.clarification import readable_text

        data = dict(values)
        for field in ("clarification_result", "last_valid_rewrite"):
            raw = data.get(field)
            if raw is None:
                continue
            try:
                if isinstance(raw, str) and len(raw) <= 36000:
                    raw = json.loads(raw)
                result = ClarificationResult.model_validate(raw)
                if not readable_text(result.content) or (
                    field == "last_valid_rewrite" and result.answer_type != "rewritten_question"
                ):
                    raise ValueError("invalid clarification content")
                data[field] = result
            except (ValidationError, ValueError, RecursionError):
                data[field] = None
                if field == "clarification_result":
                    data["clarification_state"] = "invalid"
        return data

    @property
    def effective_rewrite(self):
        latest = self.clarification_result
        if latest and latest.answer_type == "rewritten_question":
            return latest
        return self.last_valid_rewrite

    @model_validator(mode="after")
    def resolve_effective_text(self) -> Self:
        paired = {
            "initial_request",
            "clarification_result",
            "last_valid_rewrite",
            "last_valid_answer_count",
            "clarification_state",
            "confirmed_answers",
            "simulated_answers",
        }
        if not (paired & self.model_fields_set):
            if not self.text:
                raise ValueError(
                    "请提交 initial_request 和 clarification_result，或通过 text 提交已澄清的需求"
                )
            return self
        if self.initial_request is None:
            raise ValueError("澄清上下文需要对应的 initial_request")
        if self.last_valid_answer_count is not None and self.last_valid_answer_count > len(
            self.confirmed_answers or []
        ):
            raise ValueError("快照答复数超过当前真实用户答复数")
        result = self.effective_rewrite
        effective = result.content if result else self.initial_request
        if "text" in self.model_fields_set and self.text.strip() != effective.strip():
            raise ValueError("text 与此次澄清状态对应的需求原文不一致")
        self.text = effective
        return self

    @field_validator("parameters")
    @classmethod
    def bounded_parameters(cls, values):
        if any(
            not key.strip() or len(key) > 100 or isinstance(v, str) and len(v) > 1000
            for key, v in values.items()
        ):
            raise ValueError("参数名需为 1 至 100 个字符，字符串参数值最多 1000 字符")
        return values


class MatchRequest(BaseModel):
    """The bundled JSON Schema further validates selectors, evidence and step shapes."""

    model_config = ConfigDict(extra="allow")
    contract_version: Literal["0.1"]
    request_id: str
    status: Literal["ready_for_match", "needs_clarification", "needs_source"]
    request: dict[str, Any]
    graph_hints: dict[str, list[dict[str, Any]]]
    semantics: dict[str, Any]
    evidence: list[dict[str, Any]]
    open_items: list[str]
