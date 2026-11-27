"""Ground company terminology or model-proposed spans in the original Chinese passages."""

import asyncio
import json
import re
from collections.abc import Iterator, Sequence

import langextract as lx
from langextract.core.base_model import BaseLanguageModel
from langextract.core.tokenizer import UnicodeTokenizer
from langextract.core.types import ScoredOutput
from langextract.resolver import Resolver

from reportprep.llm.client import DeepSeekClient
from .documents import Passage


# Vocabulary seeds for deterministic rebuilding. Business conditions and prices come from case SQL.
VOCABULARY = {
    "业务动作": ("余额修改", "补卡", "换表", "缴费", "充值", "退费", "开票", "立户", "抄表", "预存", "收费"),
    "人员角色": ("操作员", "操作人", "收费员", "申请人", "换表员", "抄表员", "经办人"),
    "统计粒度": ("每一次", "每一笔", "每户", "单户", "单表", "按户", "分公司", "片区", "表册", "阶梯"),
    "业务字段": (
        "缴费日期",
        "换表日期",
        "补卡时间",
        "水表状态",
        "用水性质",
        "用水类别",
        "表身号",
        "旧卡号",
        "户号",
        "户名",
        "地址",
        "结算方式",
        "上月底数",
        "本月底数",
        "单据编号",
        "备注",
    ),
    "业务指标": (
        "实收金额",
        "实收总计",
        "缴费金额",
        "手续费",
        "上期余额",
        "本期余额",
        "可用余额",
        "不含税金额",
        "水资源税",
        "水资源费",
        "污水费",
        "水量费",
        "水费",
        "用水量",
        "水量",
        "税额",
        "水价",
        "污价",
    ),
    "计算动作": ("合计", "总计", "小计", "去重", "求和", "汇总", "分组", "常量", "取整", "分别计算"),
    "业务条件": ("日期区间", "排除", "筛选", "低保水费", "指定日期", "限定区间"),
}
TERM_TYPES = {term: kind for kind, terms in VOCABULARY.items() for term in terms}
TERM_PATTERN = re.compile("|".join(re.escape(term) for term in sorted(TERM_TYPES, key=len, reverse=True)))
TOKENIZER = UnicodeTokenizer()


class DeepSeekExtractorModel(BaseLanguageModel):
    """Adapt the application's JSON chat client to LangExtract's public inference interface."""

    def __init__(self, client: DeepSeekClient):
        super().__init__()
        self.client = client

    def infer(self, batch_prompts: Sequence[str], **kwargs) -> Iterator[Sequence[ScoredOutput]]:
        for prompt in batch_prompts:
            result = asyncio.run(self.client.generate_json([{"role": "user", "content": prompt}]))
            if not isinstance(result.get("extractions"), list):
                raise ValueError("模型结果缺少 LangExtract 要求的 extractions 数组")
            yield [ScoredOutput(score=1.0, output=json.dumps(result, ensure_ascii=False))]


def _model_spans(source: Passage, model: BaseLanguageModel):
    sample = lx.data.ExampleData(
        text="按每一笔缴费的实收金额汇总。",
        extractions=[
            lx.data.Extraction(extraction_class=kind, extraction_text=word)
            for kind, word in (
                ("统计粒度", "每一笔"),
                ("业务动作", "缴费"),
                ("业务指标", "实收金额"),
                ("计算动作", "汇总"),
            )
        ],
    )
    result = lx.extract(
        text_or_documents=source.text,
        model=model,
        examples=[sample],
        prompt_description=(
            "逐字摘录与报表需求有关的动作、角色、粒度、字段、指标、计算动作和业务条件，"
            "每项都必须是本段的连续原文，按出现顺序列出。只使用以下类别："
            + "、".join(VOCABULARY)
            + "。保留原文的限定词。不要推断库、表或定价。按示例返回 JSON。"
        ),
        tokenizer=TOKENIZER,
        fence_output=False,
        use_schema_constraints=False,
        show_progress=False,
        batch_length=1,
        max_workers=1,
        max_char_buffer=3500,
        resolver_params={"suppress_parse_errors": False},
    )
    return result.extractions or []


def extract_mentions(source: Passage, model: BaseLanguageModel | None) -> tuple[list[dict], int]:
    if model is None:
        candidates = [
            lx.data.Extraction(extraction_class=TERM_TYPES[m[0]], extraction_text=m[0])
            for m in TERM_PATTERN.finditer(source.text)
        ]
        spans = (
            Resolver().align(
                candidates,
                source.text,
                token_offset=0,
                tokenizer_inst=TOKENIZER,
                enable_fuzzy_alignment=False,
            )
            if candidates
            else []
        )
    else:
        spans = _model_spans(source, model)

    mentions = []
    rejected = 0
    for span in spans:
        at = span.char_interval
        if (
            not at
            or span.extraction_class not in VOCABULARY
            or source.text[at.start_pos : at.end_pos] != span.extraction_text
        ):
            rejected += 1
            continue
        mentions.append(
            {
                "kind": span.extraction_class,
                "text": span.extraction_text,
                "start_char": source.start + at.start_pos,
                "end_char": source.start + at.end_pos,
                "line": source.line + source.text.count("\n", 0, at.start_pos),
                "section": source.section,
            }
        )
    return mentions, rejected
