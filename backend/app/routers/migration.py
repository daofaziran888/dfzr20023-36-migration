"""批次迁移跨模块 API。

把码段迁移对照单、扫码查验、溯源发布与质检更正串成一条可核验的迁移链路：

* 管理员应用新批次映射（切换对照单）；
* 旧纸码查询（迁移后仍可回查真实发生过的查验与旧报告）；
* 扫码查验提交 / 离线终端复联回传（幂等、归属判定、按纸码回写扫码数）；
* 待归属人工核验（责任到人，否则不出有效放行）；
* 质检更正（走统一批次标识，按区位只影响本区待发布的码）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import AliasChoices, BaseModel, Field

from app.services.batch_migration import BatchMigrationService
from app.services.quality import QualityService
from app.services.scan_record import ScanRecordService
from app.store import store

router = APIRouter(prefix="/api/migration", tags=["批次迁移"])

migration_svc = BatchMigrationService()
scan_svc = ScanRecordService()
quality_svc = QualityService()


class SwitchPayload(BaseModel):
    mapping_id: int | None = None


class ScanPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class EventPayload(BaseModel):
    event_no: str = Field(
        default="", validation_alias=AliasChoices("event_no", "客户事件号"))


class VerifyPayload(BaseModel):
    model_config = {"populate_by_name": True}

    scan_id: int = Field(validation_alias=AliasChoices("scan_id", "查验记录号"))
    unified_batch: str = Field(
        default="", validation_alias=AliasChoices("unified_batch", "统一批次标识"))
    responsible: str = Field(
        default="", validation_alias=AliasChoices("responsible", "核验责任人"))


class CorrectPayload(BaseModel):
    model_config = {"populate_by_name": True}

    report_id: int = Field(validation_alias=AliasChoices("report_id", "报告号"))
    unified_batch: str = Field(
        default="", validation_alias=AliasChoices("unified_batch", "统一批次标识"))
    new_grade: str = Field(
        default="", validation_alias=AliasChoices("new_grade", "新判级"))
    new_result: str = Field(
        default="", validation_alias=AliasChoices("new_result", "新检测结果"))
    operator: str = Field(
        default="", validation_alias=AliasChoices("operator", "更正人"))


@router.post("/mapping/{mapping_id}/switch")
def switch_mapping(mapping_id: int) -> dict[str, Any]:
    """管理员应用新批次映射。"""
    entry, message = migration_svc.switch_mapping(mapping_id)
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.get("/lookup")
def lookup_paper_code(paper_code: str = "", legacy_batch: str = "") -> dict[str, Any]:
    """旧纸码/旧批次回查：映射切换后仍能查到当时真实发生的查验与旧报告。"""
    paper_code = (paper_code or "").strip()
    legacy_batch = (legacy_batch or "").strip()
    if not paper_code and not legacy_batch:
        return {"ok": False, "message": "请提供纸码或旧批次名"}

    scans = [
        row for row in store.rows("scan_record")
        if (not paper_code or str(row.get("纸码", "")).strip() == paper_code)
        and (not legacy_batch or str(row.get("旧批次名", "")).strip() == legacy_batch)
    ]
    traces = [
        row for row in store.rows("trace_link")
        if (not paper_code or str(row.get("溯源码", "")).strip() == paper_code)
        and (not legacy_batch or str(
            row.get("旧批次名") or row.get("产品批次", "")).strip() == legacy_batch)
    ]
    reports = [
        row for row in store.rows("quality")
        if not legacy_batch
        or str(row.get("旧批次名") or row.get("检测批次", "")).strip() == legacy_batch
    ]
    mappings = [
        row for row in store.rows("batch_migration")
        if not legacy_batch or str(row.get("旧批次名", "")).strip() == legacy_batch
    ]

    # 历史真实回执原样呈现；待归属/待核查只给原始码，不给有效放行结论。
    history = [
        {
            "scan_id": row.get("id"),
            "纸码": row.get("纸码"),
            "旧批次名": row.get("旧批次名"),
            "status": row.get("status"),
            "原查验结果": row.get("原查验结果"),
            "回执结果": row.get("回执结果"),
            "统一批次标识": row.get("统一批次标识"),
            "养殖区": row.get("养殖区"),
            "产地印章": row.get("产地印章"),
            "查验时间": row.get("查验时间"),
            "核验责任人": row.get("核验责任人"),
        }
        for row in scans
    ]
    return {
        "ok": True,
        "paper_code": paper_code,
        "legacy_batch": legacy_batch,
        "mappings": mappings,
        "scan_history": history,
        "trace_codes": traces,
        "quality_reports": reports,
        "has_valid_receipt": any(row.get("status") == "已回执" for row in scans),
    }


@router.post("/scan")
def submit_scan(payload: ScanPayload) -> dict[str, Any]:
    """受理一次扫码查验（在线/离线均幂等）。"""
    entry, message = scan_svc.submit_scan(payload.values)
    return {"ok": True, "message": message, "entry": entry}


@router.post("/scan/flush")
def flush_offline(payload: EventPayload) -> dict[str, Any]:
    """离线旧终端复联后回传原查验结果。"""
    entry, message = scan_svc.flush_offline(payload.event_no)
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.post("/scan/verify")
def verify_pending(payload: VerifyPayload) -> dict[str, Any]:
    """对待归属/待核查查验人工核验，责任到人后才出回执。"""
    entry, message = scan_svc.verify_pending(
        payload.scan_id, payload.unified_batch, payload.responsible)
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.post("/quality/correct")
def quality_correct(payload: CorrectPayload) -> dict[str, Any]:
    """质量检测依据码段迁移对照单受理西区等区位的质检更正。"""
    entry, message = quality_svc.correct_report(
        payload.report_id, payload.unified_batch,
        payload.new_grade, payload.new_result, payload.operator)
    return {"ok": entry is not None, "message": message, "entry": entry}
