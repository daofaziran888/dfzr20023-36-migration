"""质量检测领域服务。

批次迁移后，质检更正必须走「统一批次标识」，并凭码段迁移对照单确认归属。
更正只能影响同养殖区、仍处于待发布的溯源码；他区已经发出的真实回执既不
失效也不会被改成未知。若该批次还有印章未匹配的旧查验，更正须等待核验。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.batch_migration import BatchMigrationService
from app.services.scan_record import (
    STATUS_PENDING_CHECK,
    STATUS_PENDING_OWNER,
    STATUS_WAITING_UPLOAD,
)
from app.store import store


class QualityService(BaseModuleService):
    MODULE = "quality"
    ENTITY = "质检报告"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "检测日期", "检测批次", "检测项目", "检测结果", "检测标准", "检测机构", "判级",
        "旧批次名", "统一批次标识", "养殖区",
    ]
    REQUIRED_FIELDS = ["检测日期", "检测批次", "检测项目"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "提交确认": "待确认",
        "提交质检报告": "已确认",
        "质检更正": "已确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def __init__(self) -> None:
        self.migrations = BatchMigrationService()

    def correct_report(
        self, report_id: int, unified_batch: str, new_grade: str,
        new_result: str, operator: str,
    ) -> tuple[dict[str, Any] | None, str]:
        """依据码段迁移对照单受理一次质检更正，并把结果同步到本区待发布溯源码。"""
        unified_batch = (unified_batch or "").strip()
        new_grade = (new_grade or "").strip()
        if not unified_batch or not new_grade:
            return None, "质检更正必须提供统一批次标识和新的判级"

        # 1) 对照单核实：统一批次标识必须有生效映射，且与报告区位一致。
        mapping = self.migrations.find_identity(unified_batch)
        if mapping is None:
            return None, (
                f"统一批次标识 {unified_batch} 没有生效的码段迁移对照单，"
                "质检更正不能凭旧批次名受理"
            )
        zone = str(mapping.get("养殖区", "")).strip()

        with store.edit(self.MODULE):
            report = store.find(self.MODULE, report_id)
            if report is None:
                return None, f"{self.ENTITY} {report_id} 不存在或已归档"
            report_zone = str(report.get("养殖区", "")).strip()
            if report_zone and report_zone != zone:
                # 不得借用另一区（如西区）的报告办理本批次更正/放行。
                return None, (
                    f"报告归属 {report_zone}，与对照单区位 {zone} 不一致，"
                    "不得借用其他养殖区的质检报告"
                )

            # 2) 旧查询的真实印章尚未与现批次匹配时，更正须等待，不能先放行。
            unresolved = [
                scan for scan in store.rows("scan_record")
                if str(scan.get("旧批次名", "")).strip() == str(mapping.get("旧批次名", ""))
                and scan.get("status") in (
                    STATUS_PENDING_OWNER, STATUS_PENDING_CHECK, STATUS_WAITING_UPLOAD)
                and (not str(scan.get("养殖区", "")).strip()
                     or str(scan.get("养殖区", "")).strip() == zone)
            ]
            if unresolved:
                owners = "、".join(
                    sorted({str(s.get("核验责任人", "")).strip()
                            for s in unresolved if s.get("核验责任人")})
                ) or "管理员"
                return None, (
                    f"该批次有 {len(unresolved)} 条旧查验的真实印章尚未匹配，"
                    f"由 {owners} 核验完成后才能受理质检更正"
                )

            report["统一批次标识"] = unified_batch
            report["旧批次名"] = report.get("旧批次名") or mapping.get("旧批次名")
            report["养殖区"] = zone
            report["判级"] = new_grade
            if new_result.strip():
                report["检测结果"] = new_result.strip()
            report["status"] = "已确认"
            report["pending"] = False
            report["abnormal"] = new_grade in ("不合格", "待复核")
            report["更正人"] = operator or "质检员"
            snapshot = dict(report)

        # 3) 区位同步：只影响本区、统一批次一致且仍待发布的溯源码；
        #    他区已发布/已回执的码保持原样，真实回执不失效、不改成未知。
        affected: list[int] = []
        with store.edit("trace_link"):
            for trace in store.rows("trace_link"):
                if str(trace.get("养殖区", "")).strip() != zone:
                    continue
                if str(trace.get("统一批次标识", "")).strip() != unified_batch:
                    continue
                if trace.get("发布状态") == "已发布" or trace.get("回执状态") == "已回执":
                    continue
                trace["质检结果"] = new_grade
                trace["质检更正"] = new_grade
                affected.append(int(trace["id"]))

        message = f"质检更正已受理（{unified_batch}/{zone}，判级：{new_grade}）"
        if affected:
            message += f"，已同步到 {len(affected)} 条本区待发布溯源码"
        else:
            message += "；本区无待发布溯源码需要更新（已发布回执保持不变）"
        return snapshot, message
