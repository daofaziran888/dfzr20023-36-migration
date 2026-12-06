"""溯源链领域服务。

批次迁移后，溯源码同时保留「旧批次名」（历史可回查）与「统一批次标识」
（带归属的新身份）。扫码发布必须先确认归属批次已生效、且没有卡住该批次
的待归属/待回传查验，未知归属一律不得放行。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.batch_migration import BatchMigrationService
from app.services.scan_record import (
    STATUS_PENDING_CHECK,
    STATUS_PENDING_OWNER,
    STATUS_WAITING_UPLOAD,
)
from app.store import store


class TraceLinkService(BaseModuleService):
    MODULE = "trace_link"
    ENTITY = "溯源码"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "产品批次", "溯源码", "养殖区", "饲料批次", "加工日期", "质检结果", "扫码数",
        "旧批次名", "统一批次标识", "发布状态", "回执状态",
    ]
    REQUIRED_FIELDS = ["产品批次", "溯源码", "养殖区"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "提交确认": "待确认",
        "提交溯源码": "已确认",
        "扫码发布": "已确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def __init__(self) -> None:
        self.migrations = BatchMigrationService()

    def _create_entry(self, values):
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        entry.setdefault("旧批次名", entry.get("产品批次", ""))
        entry.setdefault("统一批次标识", "")
        entry.setdefault("发布状态", "待发布")
        entry.setdefault("回执状态", "待发布")
        return entry, []

    def _run_action(self, entry_id: int, action: str):
        if action != "扫码发布":
            return super()._run_action(entry_id, action)

        # 基类已持有 trace_link 写事务，直接在同一事务内判定并改记录，
        # 不再嵌套 store.edit（避免独立连接上的锁冲突）。
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        unified = str(entry.get("统一批次标识", "")).strip()
        legacy = str(entry.get("旧批次名") or entry.get("产品批次", "")).strip()
        zone = str(entry.get("养殖区", "")).strip()

        # 1) 必须存在与本区位一致的生效映射，未知归属不得发布。
        mapping = self.migrations.find_identity(unified) if unified else None
        if mapping is None:
            mapping = next(
                (m for m in self.migrations.active_mappings(legacy)
                 if str(m.get("养殖区", "")).strip() == zone),
                None,
            )
        if mapping is None:
            return None, (
                f"旧批次名 {legacy} 在 {zone} 没有生效的迁移映射，"
                "归属未知，不能扫码发布"
            )

        # 2) 与本批次（同旧批次名且归属本区位，或归属未定但指向本旧批次）
        #    有关的待归属/待核查/待回传查验必须先核验，不得带疑放行。
        blocking = [
            scan for scan in store.rows("scan_record")
            if str(scan.get("旧批次名", "")).strip() == legacy
            and scan.get("status") in (
                STATUS_PENDING_OWNER, STATUS_PENDING_CHECK, STATUS_WAITING_UPLOAD)
            and (
                not str(scan.get("养殖区", "")).strip()
                or str(scan.get("养殖区", "")).strip() == zone
            )
        ]
        if blocking:
            owners = "、".join(
                sorted({str(s.get("核验责任人", "")).strip()
                        for s in blocking if s.get("核验责任人")})
            ) or "管理员"
            return None, (
                f"还有 {len(blocking)} 条旧码查验待核验（责任人：{owners}），"
                "真实印章与现批次匹配前不得扫码发布"
            )

        entry["统一批次标识"] = mapping.get("统一批次标识", unified)
        entry["发布状态"] = "已发布"
        entry["回执状态"] = "已回执"
        entry["status"] = "已确认"
        entry["pending"] = False
        return entry, f"溯源码已按 {entry['统一批次标识']}（{zone}）扫码发布"
