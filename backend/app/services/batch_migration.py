"""码段迁移对照单领域服务。

承载从旧批次名到「带归属的统一批次标识」的迁移映射。同一旧批次名在不同
养殖区可以（也必须）存在互相独立的映射身份；映射生效后，质检更正、扫码
发布与旧码查验都以这里的对照关系为准。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class BatchMigrationService(BaseModuleService):
    MODULE = "batch_migration"
    ENTITY = "码段迁移对照单"
    OPERATION_TERM = "切换映射"
    LIST_FIELDS = [
        "旧批次名", "统一批次标识", "养殖区", "码段范围", "产地印章",
        "核验责任人", "切换时间", "备注",
    ]
    REQUIRED_FIELDS = ["旧批次名", "统一批次标识", "养殖区", "产地印章"]
    # 待切换 -> 生效 -> 已停用；待归属是独立状态，用于无确定归属、待人工核验的对照项。
    STATUS_ORDER = ["待切换", "生效", "待归属", "已停用"]
    ACTION_RULES = {"切换映射": "生效", "停用映射": "已停用", "标记待归属": "待归属"}
    NEGATIVE_ACTIONS: list[str] = []

    # ---------- 对照关系查询 ----------

    def active_mappings(self, legacy_batch: str) -> list[dict[str, Any]]:
        """返回某旧批次名当前所有生效映射（可能跨多个养殖区）。"""
        legacy = (legacy_batch or "").strip()
        return [
            row for row in store.rows(self.MODULE)
            if str(row.get("旧批次名", "")).strip() == legacy
            and row.get("status") == "生效"
        ]

    def find_mapping(self, mapping_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, mapping_id)

    def find_identity(self, unified_batch: str) -> dict[str, Any] | None:
        """按统一批次标识找到生效映射。"""
        unified = (unified_batch or "").strip()
        return next(
            (row for row in store.rows(self.MODULE)
             if str(row.get("统一批次标识", "")).strip() == unified
             and row.get("status") == "生效"),
            None,
        )

    def paper_in_range(self, mapping: dict[str, Any], paper_code: str) -> bool:
        """纸码是否落在该对照单登记的码段范围内（前缀+序号区间的宽松匹配）。"""
        segment = str(mapping.get("码段范围", "")).strip()
        paper = (paper_code or "").strip()
        if not segment or not paper:
            return False
        if "~" not in segment:
            return paper.startswith(segment)
        start, end = (part.strip() for part in segment.split("~", 1))
        prefix = start.rstrip("0123456789")
        if not paper.startswith(prefix):
            return False

        def tail(code: str) -> int | None:
            digits = "".join(ch for ch in code if ch.isdigit())
            return int(digits) if digits else None

        start_no, end_no, paper_no = tail(start), tail(end), tail(paper)
        if None in (start_no, end_no, paper_no):
            return start <= paper <= end
        return start_no <= paper_no <= end_no

    # ---------- 登记与状态流转 ----------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        legacy = str(values.get("旧批次名", "")).strip()
        zone = str(values.get("养殖区", "")).strip()
        unified = str(values.get("统一批次标识", "")).strip()
        # 统一批次标识全局唯一；同一(旧批次名, 养殖区)只允许一条对照单。
        if any(str(row.get("统一批次标识", "")).strip() == unified for row in rows):
            return None, [f"统一批次标识 {unified} 已存在，不能重复登记"]
        if any(
            str(row.get("旧批次名", "")).strip() == legacy
            and str(row.get("养殖区", "")).strip() == zone
            and row.get("status") in ("待切换", "生效", "待归属")
            for row in rows
        ):
            return None, [f"旧批次名 {legacy} 在 {zone} 已存在未停用的对照单"]
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = "待切换"
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def switch_mapping(self, mapping_id: int) -> tuple[dict[str, Any] | None, str]:
        """管理员应用新批次映射：待切换/待归属 -> 生效，并记录切换时间。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, mapping_id)
            if entry is None:
                return None, f"{self.ENTITY} {mapping_id} 不存在或已归档"
            if entry.get("status") == "生效":
                return None, "该对照单已生效，重复切换不会产生新映射"
            if entry.get("status") == "已停用":
                return None, "已停用的对照单不能重新切换，请登记新对照单"
            entry["status"] = "生效"
            entry["pending"] = False
            entry["切换时间"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            return entry, (
                f"映射已切换：旧批次名 {entry.get('旧批次名')}（{entry.get('养殖区')}）"
                f" -> {entry.get('统一批次标识')}"
            )

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "切换映射":
            return self.switch_mapping(entry_id)
        return super()._run_action(entry_id, action)
