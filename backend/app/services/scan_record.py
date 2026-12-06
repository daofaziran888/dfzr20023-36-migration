"""扫码查验记录领域服务。

覆盖旧纸码查询、离线终端累计查验、映射切换前后的归属判定与回执。关键约束：

* 重复提交按客户事件号（缺失时按纸码+时间+终端派生）幂等，一次有效查验绝不计两遍；
* 无生效映射 -> 待核查（呈现原始码，不产生放行）；
* 同名批次跨区且无印章/区位证据 -> 待归属，必须由明确责任人核验；
* 离线旧终端的查验先落「待回传」，复联回传时再按真实产地印章解析；
* 只有真实回执（已回执）才会回写溯源链扫码数，且回写按纸码精确命中，
  不会记到同名的另一批次上。
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.batch_migration import BatchMigrationService
from app.store import store


# 解析后的查验状态。
STATUS_VERIFIED = "已回执"
STATUS_PENDING_OWNER = "待归属"
STATUS_PENDING_CHECK = "待核查"
STATUS_WAITING_UPLOAD = "待回传"
STATUS_REJECTED = "已拒绝"


class ScanRecordService(BaseModuleService):
    MODULE = "scan_record"
    ENTITY = "扫码查验记录"
    OPERATION_TERM = "提交查验"
    LIST_FIELDS = [
        "纸码", "旧批次名", "统一批次标识", "养殖区", "产地印章", "客户端",
        "查验时间", "上传时间", "客户事件号", "离线", "原查验结果",
        "回执结果", "核验责任人", "备注",
    ]
    REQUIRED_FIELDS = ["纸码", "旧批次名", "客户端"]
    STATUS_ORDER = [
        STATUS_WAITING_UPLOAD, STATUS_PENDING_CHECK, STATUS_PENDING_OWNER,
        STATUS_VERIFIED, STATUS_REJECTED,
    ]
    ACTION_RULES = {"拒绝放行": STATUS_REJECTED}
    NEGATIVE_ACTIONS = ["拒绝放行"]

    def __init__(self) -> None:
        self.migrations = BatchMigrationService()

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        entry, _message = self.submit_scan(values)
        return entry, []

    def submit_scan(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any], str]:
        """受理一次扫码查验（在线或离线），返回记录与受理说明。"""
        paper = str(values.get("纸码", "")).strip()
        legacy = str(values.get("旧批次名", "")).strip()
        client = str(values.get("客户端", "")).strip()
        seal = str(values.get("产地印章", "")).strip()
        zone_hint = str(values.get("养殖区", "")).strip()
        event_no = str(values.get("客户事件号", "")).strip()
        offline = bool(values.get("离线"))
        idem = event_no or self._derive_idem(paper, values.get("查验时间"), client)

        with store.edit(self.MODULE):
            existing = self._find_by_idem(idem)
            if existing is not None:
                # 幂等：重复提交原样返回，不再解析、不计扫码数。
                return existing, f"查验 {idem} 已受理，重复提交不重复计数"

            rows = store.rows(self.MODULE)
            entry: dict[str, Any] = {
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                "纸码": paper,
                "旧批次名": legacy,
                "统一批次标识": "",
                "养殖区": zone_hint,
                "产地印章": seal,
                "客户端": client,
                "查验时间": values.get("查验时间")
                or datetime.now().strftime("%Y-%m-%d %H:%M"),
                "上传时间": "" if offline else datetime.now().strftime("%Y-%m-%d %H:%M"),
                "客户事件号": event_no,
                "离线": offline,
                "幂等键": idem,
                "原查验结果": str(values.get("原查验结果", "")).strip(),
                "回执结果": "",
                "核验责任人": "",
                "备注": str(values.get("备注", "")).strip(),
                "abnormal": False,
            }

            if offline:
                # 离线终端：先留存证据，复联回传时才解析归属。
                entry["status"] = STATUS_WAITING_UPLOAD
                entry["pending"] = True
                rows.append(entry)
                return entry, "离线查验已暂存，待终端复联后回传原查验结果"

            resolution = self.resolve(legacy, zone_hint, seal, paper)
            entry.update(resolution)
            rows.append(entry)

        if entry["status"] == STATUS_VERIFIED:
            self._bump_trace_counter(paper)
        return entry, self._resolution_message(entry)

    def flush_offline(self, event_no: str) -> tuple[dict[str, Any] | None, str]:
        """码头旧终端复联后回传原查验结果，按真实产地印章重新解析。"""
        event_no = (event_no or "").strip()
        with store.edit(self.MODULE):
            entry = next(
                (row for row in store.rows(self.MODULE)
                 if str(row.get("客户事件号", "")).strip() == event_no
                 or str(row.get("幂等键", "")).strip() == event_no),
                None,
            )
            if entry is None:
                return None, f"未找到离线查验事件 {event_no}"
            if entry.get("status") != STATUS_WAITING_UPLOAD:
                return entry, "该查验已回传，重复回传不重复计数"
            resolution = self.resolve(
                str(entry.get("旧批次名", "")),
                str(entry.get("养殖区", "")),
                str(entry.get("产地印章", "")),
                str(entry.get("纸码", "")),
            )
            entry.update(resolution)
            entry["上传时间"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            entry["离线"] = False
            verified = entry["status"] == STATUS_VERIFIED
            paper = str(entry.get("纸码", ""))
        if verified:
            self._bump_trace_counter(paper)
        return entry, self._resolution_message(entry)

    def verify_pending(
        self, scan_id: int, unified_batch: str, responsible: str,
    ) -> tuple[dict[str, Any] | None, str]:
        """对「待归属/待核查」查验人工核验归属，责任到人后才能出回执。"""
        unified_batch = (unified_batch or "").strip()
        responsible = (responsible or "").strip()
        if not unified_batch or not responsible:
            return None, "核验必须给出统一批次标识和明确的核验责任人"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, scan_id)
            if entry is None:
                return None, f"{self.ENTITY} {scan_id} 不存在或已归档"
            if entry.get("status") == STATUS_VERIFIED:
                return None, "该查验已出具回执，不能重复核验"
            mapping = self.migrations.find_identity(unified_batch)
            if mapping is None:
                return None, f"统一批次标识 {unified_batch} 没有生效的码段迁移对照单"
            # 归属核验同样受印章约束：带印章的旧码只能归到印章一致的批次。
            seal = str(entry.get("产地印章", "")).strip()
            if seal and seal != mapping.get("产地印章"):
                return None, "真实印章与该批次产地印章不一致，不得归入此批次"
            entry["统一批次标识"] = unified_batch
            entry["养殖区"] = mapping.get("养殖区", "")
            entry["核验责任人"] = responsible
            entry["status"] = STATUS_VERIFIED
            entry["pending"] = False
            entry["abnormal"] = False
            entry["回执结果"] = entry.get("原查验结果") or "合格"
            paper = str(entry.get("纸码", ""))
        self._bump_trace_counter(paper)
        return entry, f"查验已核验归至 {unified_batch}（{entry['养殖区']}），回执由 {responsible} 负责"

    # ------------------------------------------------------------------
    # 归属解析（纯读逻辑，须在 scan_record 写事务内调用）
    # ------------------------------------------------------------------

    def resolve(
        self, legacy: str, zone_hint: str, seal: str, paper: str,
    ) -> dict[str, Any]:
        mappings = self.migrations.active_mappings(legacy)
        if not mappings:
            # 无映射：呈现待核查与原始码，任何情况下都不产生有效放行。
            return {
                "status": STATUS_PENDING_CHECK, "pending": True, "abnormal": True,
                "统一批次标识": "", "养殖区": "",
                "核验责任人": "管理员待指派", "回执结果": "",
            }

        matched = self._match_mapping(mappings, seal, zone_hint, paper)
        if matched is not None:
            return {
                "status": STATUS_VERIFIED, "pending": False, "abnormal": False,
                "统一批次标识": matched.get("统一批次标识", ""),
                "养殖区": matched.get("养殖区", ""),
                "核验责任人": matched.get("核验责任人", ""),
                "回执结果": "合格",
            }

        # 有映射但证据不足以在同名批次间定归属：进入有明确核验责任的待归属。
        responsible = "、".join(
            sorted({str(m.get("核验责任人", "")).strip() for m in mappings if m.get("核验责任人")})
        ) or "管理员待指派"
        return {
            "status": STATUS_PENDING_OWNER, "pending": True, "abnormal": True,
            "统一批次标识": "", "养殖区": "",
            "核验责任人": responsible, "回执结果": "",
        }

    def _match_mapping(
        self, mappings: list[dict[str, Any]], seal: str, zone_hint: str, paper: str,
    ) -> dict[str, Any] | None:
        # 1) 真实产地印章是最高优先级证据。
        if seal:
            sealed = [m for m in mappings if str(m.get("产地印章", "")).strip() == seal]
            if len(sealed) == 1:
                return sealed[0]
            if len(sealed) > 1:
                in_range = [m for m in sealed if self.migrations.paper_in_range(m, paper)]
                if len(in_range) == 1:
                    return in_range[0]
                return None  # 印章仍不能区分，转人工，不得猜归属。
            # 带了印章却和任一映射都不一致：不能放行，交由待归属核验。
            return None
        # 2) 无印章时，区位证据只在恰好能唯一定位时使用。
        if zone_hint:
            zoned = [m for m in mappings if str(m.get("养殖区", "")).strip() == zone_hint]
            if len(zoned) == 1:
                return zoned[0]
        # 3) 唯一映射且纸码落在其码段内，可直接归属。
        if len(mappings) == 1 and self.migrations.paper_in_range(mappings[0], paper):
            return mappings[0]
        return None

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _derive_idem(paper: str, scan_time: Any, client: str) -> str:
        raw = "|".join([paper, str(scan_time or ""), client])
        return "IDM-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def _find_by_idem(self, idem_key: str) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows(self.MODULE)
             if str(row.get("幂等键", "")).strip() == idem_key),
            None,
        )

    @staticmethod
    def _bump_trace_counter(paper: str) -> None:
        """有效回执按纸码精确回写溯源链扫码数，绝不记到同名另一批次。"""
        if not paper:
            return
        with store.edit("trace_link"):
            target = next(
                (row for row in store.rows("trace_link")
                 if str(row.get("溯源码", "")).strip() == paper),
                None,
            )
            if target is None:
                return
            try:
                current = int(str(target.get("扫码数", "0")).strip() or "0")
            except ValueError:
                current = 0
            target["扫码数"] = str(current + 1)

    @staticmethod
    def _resolution_message(entry: dict[str, Any]) -> str:
        status = entry.get("status")
        if status == STATUS_VERIFIED:
            return (
                f"命中 {entry.get('养殖区')} / {entry.get('统一批次标识')}，"
                f"已出具回执；下一步由 {entry.get('核验责任人') or '系统'} 归档"
            )
        if status == STATUS_PENDING_OWNER:
            return (
                f"旧批次名 {entry.get('旧批次名')} 存在多个同名批次，归属待定；"
                f"下一步由 {entry.get('核验责任人')} 核验真实印章与现批次"
            )
        if status == STATUS_PENDING_CHECK:
            return (
                f"旧码 {entry.get('纸码')} 无生效迁移映射，转待核查；"
                "未知归属不得产生有效放行"
            )
        return "查验已受理"

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 基类 run_action 已持有本模块写事务，这里直接在同一事务内改记录，
        # 不能再嵌套 store.edit，否则会在独立连接上触发 database is locked。
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "拒绝放行":
            if entry.get("status") == STATUS_VERIFIED:
                return None, "已出具真实回执的查验不能拒绝放行"
            entry["status"] = STATUS_REJECTED
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "查验已拒绝放行，未产生有效回执"
        return super()._run_action(entry_id, action)
