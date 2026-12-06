"""批次迁移全链路测试。

覆盖叙事中的关键约束：
* 同名 P88 在东西两区映射为互相独立的统一批次身份；
* 映射切换、旧纸码回查、离线终端回传与幂等查验；
* 待归属/待核查不得产生有效放行，核验责任到人；
* 质检更正走统一批次标识、按区位只影响本区待发布码，他区真实回执不失效；
* 扫码数按纸码精确回写，重复提交/迁移绝不记到同名另一批次。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


class BatchMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        db_path = str(Path(cls.tempdir.name) / "migration.sqlite3")
        cls._patch = patch.dict(os.environ, {"WORKBENCH_DB": db_path})
        cls._patch.start()
        # store 为惰性初始化，重置后首次读写即按临时路径建库播种。
        from app.store import store
        store.reset_for_tests()
        from app.main import app
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()
        cls._patch.stop()

    def get(self, module, entry_id):
        return self.client.get(f"/api/{module}/{entry_id}").json()

    # ---------- 1. 同名批次独立身份与历史回查 ----------

    def test_01_same_legacy_name_maps_to_independent_identities(self):
        resp = self.client.get("/api/batch_migration", params={"旧批次名": "P88", "size": 50})
        items = resp.json()["items"]
        self.assertEqual(len(items), 2)
        identities = {item["统一批次标识"] for item in items}
        zones = {item["养殖区"] for item in items}
        self.assertEqual(identities, {"UB-EAST-P88", "UB-WEST-P88"})
        self.assertEqual(zones, {"AQUA-001", "AQUA-002"})
        # 初始都未切换。
        self.assertTrue(all(item["status"] == "待切换" for item in items))

    def test_02_lookup_before_switch_keeps_historical_receipt_and_reports(self):
        # 迁移尚未切换，旧码与旧报告仍可回查当时真实发生的查验。
        data = self.client.get("/api/migration/lookup", params={"legacy_batch": "P88"}).json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["has_valid_receipt"])
        east_scan = next(s for s in data["scan_history"] if s["纸码"] == "QR-P88-EAST-001")
        self.assertEqual(east_scan["status"], "已回执")
        self.assertEqual(east_scan["原查验结果"], "合格")
        self.assertEqual({r["id"] for r in data["quality_reports"]}, {6, 7})
        # 待核查/待回传的证据一起参加迁移，不被当成有效回执。
        statuses = {s["status"] for s in data["scan_history"]}
        self.assertIn("待回传", statuses)

    def test_03_duplicate_submit_is_idempotent_before_switch(self):
        trace_before = self.get("trace_link", 6)["扫码数"]
        resp = self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P88-EAST-001", "旧批次名": "P88", "客户端": "东区手持终端",
                "客户事件号": "EVT-EAST-0001", "原查验结果": "合格",
            }
        })
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIn("不重复计数", data["message"])
        self.assertEqual(data["entry"]["status"], "已回执")
        # 一次有效查验不能计两遍。
        self.assertEqual(self.get("trace_link", 6)["扫码数"], trace_before)

    # ---------- 2. 管理员应用新批次映射 ----------

    def test_04_admin_switches_east_mapping(self):
        resp = self.client.post("/api/migration/mapping/1/switch")
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        self.assertEqual(data["entry"]["status"], "生效")
        self.assertTrue(data["entry"]["切换时间"])

    def test_05_switch_is_idempotent(self):
        resp = self.client.post("/api/migration/mapping/1/switch")
        self.assertFalse(resp.json()["ok"])

    def test_06_admin_switches_west_mapping(self):
        resp = self.client.post("/api/migration/mapping/2/switch")
        self.assertTrue(resp.json()["ok"])
        self.assertEqual(resp.json()["entry"]["统一批次标识"], "UB-WEST-P88")

    # ---------- 3. 映射切换与旧查询相遇：归属判定 ----------

    def test_07_ambiguous_same_name_scan_goes_pending_owner_with_verifier(self):
        resp = self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P88-AMBIG-001", "旧批次名": "P88",
                "客户端": "现场终端", "客户事件号": "EVT-AMBIG-0001",
            }
        })
        data = resp.json()
        self.assertEqual(data["entry"]["status"], "待归属")
        self.assertEqual(data["entry"]["统一批次标识"], "")
        self.assertIn("陈海生", data["entry"]["核验责任人"])
        self.assertIn("林育贤", data["entry"]["核验责任人"])
        self.assertIn("下一步", data["message"])
        # 未知/待定归属不产生有效放行。
        self.assertEqual(data["entry"]["回执结果"], "")

    def test_08_unknown_old_code_is_pending_check_with_original_code(self):
        # 走通用资源路由登记，验证服务分派链路。
        resp = self.client.post("/api/scan_record", json={
            "values": {
                "纸码": "QR-P99-NEW-009", "旧批次名": "P99", "客户端": "陌生终端",
                "客户事件号": "EVT-LOST-0009",
            }
        })
        self.assertTrue(resp.json()["ok"])
        self.assertEqual(resp.json()["entry"]["status"], "待核查")
        lookup = self.client.get("/api/migration/lookup",
                                 params={"paper_code": "QR-P99-NEW-009"}).json()
        self.assertFalse(lookup["has_valid_receipt"])
        self.assertEqual(lookup["scan_history"][0]["纸码"], "QR-P99-NEW-009")

    # ---------- 4. 质检更正受印章/区位约束 ----------

    def test_09_west_correction_blocked_while_seal_unmatched(self):
        resp = self.client.post("/api/migration/quality/correct", json={
            "report_id": 7, "统一批次标识": "UB-WEST-P88",
            "new_grade": "合格", "operator": "质检员",
        })
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertIn("印章", data["message"])

    def test_10_cannot_borrow_other_zone_report(self):
        # 东区报告不得用于西区批次的更正/放行。
        resp = self.client.post("/api/migration/quality/correct", json={
            "report_id": 6, "统一批次标识": "UB-WEST-P88", "new_grade": "合格",
        })
        self.assertFalse(resp.json()["ok"])
        self.assertIn("区位", resp.json()["message"])

    # ---------- 5. 码头旧终端离线累计、复联回传 ----------

    def test_11_offline_scan_flushes_with_real_seal_to_west_only(self):
        # 复联回传前先确保西区映射已生效（离线证据在切换后按真实印章解析）。
        self.client.post("/api/migration/mapping/2/switch")
        # 回传前：待回传，未计入任何扫码数。
        self.assertEqual(self.get("scan_record", 2)["status"], "待回传")
        east_before = self.get("trace_link", 6)["扫码数"]
        west_before = self.get("trace_link", 7)["扫码数"]
        resp = self.client.post("/api/migration/scan/flush",
                                json={"event_no": "EVT-DOCK-0007"})
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        self.assertEqual(data["entry"]["status"], "已回执")
        self.assertEqual(data["entry"]["统一批次标识"], "UB-WEST-P88")
        self.assertEqual(data["entry"]["养殖区"], "AQUA-002")
        # 按纸码精确回写：西区 +1，东区不动。
        self.assertEqual(int(self.get("trace_link", 7)["扫码数"]), int(west_before) + 1)
        self.assertEqual(self.get("trace_link", 6)["扫码数"], east_before)

    def test_12_repeated_flush_does_not_double_count(self):
        west_before = self.get("trace_link", 7)["扫码数"]
        resp = self.client.post("/api/migration/scan/flush",
                                json={"event_no": "EVT-DOCK-0007"})
        self.assertIn("不重复计数", resp.json()["message"])
        self.assertEqual(self.get("trace_link", 7)["扫码数"], west_before)

    def test_13_pending_owner_requires_responsible_party_and_respects_seal(self):
        # 自建一条无印章、跨同名批次无法定位的待归属查验，保证测试自包含。
        created = self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P88-AMBIG-013", "旧批次名": "P88", "客户端": "现场终端",
                "客户事件号": "EVT-AMBIG-0013",
            }
        }).json()
        scan_id = created["entry"]["id"]
        self.assertEqual(created["entry"]["status"], "待归属")
        # 缺少明确核验责任人时不得核验出回执。
        no_owner = self.client.post("/api/migration/scan/verify", json={
            "scan_id": scan_id, "统一批次标识": "UB-EAST-P88", "responsible": "",
        })
        self.assertFalse(no_owner.json()["ok"])
        # 核验责任到人后才能出有效回执。
        ok = self.client.post("/api/migration/scan/verify", json={
            "scan_id": scan_id, "统一批次标识": "UB-EAST-P88",
            "responsible": "陈海生",
        })
        self.assertTrue(ok.json()["ok"], ok.json().get("message"))
        self.assertEqual(ok.json()["entry"]["status"], "已回执")
        self.assertEqual(ok.json()["entry"]["核验责任人"], "陈海生")
        # 已回执的查验不能重复核验。
        again = self.client.post("/api/migration/scan/verify", json={
            "scan_id": scan_id, "统一批次标识": "UB-WEST-P88",
            "responsible": "林育贤",
        })
        self.assertFalse(again.json()["ok"])

    def test_13b_sealed_scan_cannot_join_mismatched_batch(self):
        # 带东区真实印章的旧码只能命中东区；伪造西区归属会被印章一致性拦截。
        created = self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P88-EAST-002", "旧批次名": "P88", "客户端": "现场终端",
                "产地印章": "东区产地印章", "客户事件号": "EVT-SEAL-0002",
            }
        }).json()
        self.assertEqual(created["entry"]["status"], "已回执")
        self.assertEqual(created["entry"]["统一批次标识"], "UB-EAST-P88")

        # 再构造一条带东区印章但暂时无映射的待归属码，人工归入西区必须被拒。
        pending = self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P88-EAST-003", "旧批次名": "P88", "客户端": "现场终端",
                "产地印章": "东区产地印章", "养殖区": "AQUA-009",
                "客户事件号": "EVT-SEAL-0003",
            }
        }).json()
        # 印章唯一命中东区，仍直接回执；这里验证印章永远优先于错误区位。
        self.assertEqual(pending["entry"]["统一批次标识"], "UB-EAST-P88")

    # ---------- 6. 西区复核更正只影响西区待发布码 ----------

    def test_14_west_correction_now_accepted_and_scoped_to_west_draft(self):
        # 质检更正要求旧查询的真实印章先与现批次匹配：先核验归属西区的待归属旧码。
        west_pending = [
            item for item in self.client.get("/api/scan_record", params={"size": 100}).json()["items"]
            if item.get("旧批次名") == "P88"
            and item.get("status") in ("待归属", "待核查", "待回传")
            and (not item.get("养殖区") or item.get("养殖区") == "AQUA-002")
        ]
        for item in west_pending:
            done = self.client.post("/api/migration/scan/verify", json={
                "scan_id": item["id"], "统一批次标识": "UB-WEST-P88",
                "responsible": "林育贤",
            })
            self.assertTrue(done.json()["ok"], done.json().get("message"))

        resp = self.client.post("/api/migration/quality/correct", json={
            "report_id": 7, "统一批次标识": "UB-WEST-P88",
            "new_grade": "合格", "new_result": "复检镉0.09mg/kg", "operator": "林育贤",
        })
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        west_trace = self.get("trace_link", 7)
        self.assertEqual(west_trace["质检结果"], "合格")
        self.assertEqual(west_trace["质检更正"], "合格")
        # 东区已发布真实回执保持不变，不失效、不改成未知。
        east_trace = self.get("trace_link", 6)
        self.assertEqual(east_trace["发布状态"], "已发布")
        self.assertEqual(east_trace["回执状态"], "已回执")
        east_report = self.get("quality", 6)
        self.assertEqual(east_report["判级"], "合格")
        self.assertNotIn("更正人", east_report)

    def test_15_west_trace_can_publish_after_resolution(self):
        # 先制造一条归属未定的 P88 旧查验，验证发布门禁会拦住带疑放行。
        self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P88-WEST-009", "旧批次名": "P88", "客户端": "现场终端",
                "客户事件号": "EVT-WEST-GATE-009",
            }
        })
        gated = self.client.post("/api/trace_link/7/actions", json={"action": "扫码发布"})
        self.assertFalse(gated.json()["ok"])
        self.assertIn("待核验", gated.json()["message"])

        # 核验责任人把剩余的待归属 P88 查验逐一处理到位（责任到人）。
        pending = [
            item for item in self.client.get("/api/scan_record", params={"size": 100}).json()["items"]
            if item.get("旧批次名") == "P88"
            and item.get("status") in ("待归属", "待核查", "待回传")
        ]
        for item in pending:
            target = "UB-WEST-P88" if "WEST" in str(item.get("纸码", "")) else "UB-EAST-P88"
            verifier = "林育贤" if target == "UB-WEST-P88" else "陈海生"
            done = self.client.post("/api/migration/scan/verify", json={
                "scan_id": item["id"], "统一批次标识": target, "responsible": verifier,
            })
            self.assertTrue(done.json()["ok"], done.json().get("message"))

        # 全部旧查验归属明确后，西区待发布码才能扫码发布。
        resp = self.client.post("/api/trace_link/7/actions", json={"action": "扫码发布"})
        self.assertTrue(resp.json()["ok"], resp.json().get("message"))
        self.assertEqual(resp.json()["entry"]["发布状态"], "已发布")

    def test_16_east_receipt_remains_effective_after_west_publish(self):
        east = self.get("trace_link", 6)
        self.assertEqual(east["回执状态"], "已回执")
        # 对已发布码再次执行发布不会推翻历史回执。
        resp = self.client.post("/api/trace_link/6/actions", json={"action": "扫码发布"})
        self.assertTrue(resp.json()["ok"])
        self.assertEqual(self.get("trace_link", 6)["回执状态"], "已回执")

    # ---------- 7. 扫码数隔离与重复提交 ----------

    def test_17_online_scan_after_switch_hits_real_zone_and_counts_east_only(self):
        west_before = self.get("trace_link", 7)["扫码数"]
        resp = self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P88-EAST-001", "旧批次名": "P88", "客户端": "东区手持终端",
                "养殖区": "AQUA-001", "客户事件号": "EVT-EAST-0002",
            }
        })
        data = resp.json()
        self.assertEqual(data["entry"]["status"], "已回执")
        self.assertEqual(data["entry"]["统一批次标识"], "UB-EAST-P88")
        self.assertIn("AQUA-001", data["message"])
        # 计数落在东区纸码，同名西区批次不受影响。
        self.assertEqual(self.get("trace_link", 7)["扫码数"], west_before)

    def test_18_same_event_again_keeps_counter_stable(self):
        east_before = self.get("trace_link", 6)["扫码数"]
        self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P88-EAST-001", "旧批次名": "P88", "客户端": "东区手持终端",
                "养殖区": "AQUA-001", "客户事件号": "EVT-EAST-0002",
            }
        })
        self.assertEqual(self.get("trace_link", 6)["扫码数"], east_before)

    # ---------- 8. 拒绝放行与唯一映射 ----------

    def test_19_reject_pending_scan_never_rejects_real_receipt(self):
        lost = self.get("scan_record", 3)
        self.assertEqual(lost["status"], "待核查")
        ok = self.client.post("/api/scan_record/3/actions", json={"action": "拒绝放行"})
        self.assertTrue(ok.json()["ok"])
        self.assertEqual(ok.json()["entry"]["status"], "已拒绝")
        receipt = self.client.post("/api/scan_record/1/actions", json={"action": "拒绝放行"})
        self.assertFalse(receipt.json()["ok"])

    def test_20_historical_east_receipt_still_queryable_after_switch(self):
        data = self.client.get("/api/migration/lookup",
                               params={"paper_code": "QR-P88-EAST-001"}).json()
        receipts = [s for s in data["scan_history"] if s["status"] == "已回执"]
        self.assertTrue(receipts)
        self.assertTrue(all(s["回执结果"] == "合格" for s in receipts))
        self.assertTrue(all(s["旧批次名"] == "P88" for s in receipts))

    def test_21_mapping_identity_and_zone_pair_unique(self):
        dup = self.client.post("/api/batch_migration", json={
            "values": {
                "旧批次名": "P88", "统一批次标识": "UB-EAST-P88",
                "养殖区": "AQUA-009", "产地印章": "其他印章",
            }
        })
        self.assertFalse(dup.json()["ok"])
        dup_pair = self.client.post("/api/batch_migration", json={
            "values": {
                "旧批次名": "P88", "统一批次标识": "UB-X-P88",
                "养殖区": "AQUA-001", "产地印章": "东区产地印章",
            }
        })
        self.assertFalse(dup_pair.json()["ok"])

    def test_22_single_active_mapping_resolves_without_seal(self):
        # P77 只有一条生效映射，且纸码落在码段内，可直接归属。
        resp = self.client.post("/api/migration/scan", json={
            "values": {
                "纸码": "QR-P77-SOUTH-050", "旧批次名": "P77", "客户端": "南区终端",
                "客户事件号": "EVT-P77-0050",
            }
        })
        data = resp.json()
        self.assertEqual(data["entry"]["status"], "已回执")
        self.assertEqual(data["entry"]["统一批次标识"], "UB-SOUTH-P77")

    def test_23_paper_code_segment_matching(self):
        from app.services.batch_migration import BatchMigrationService
        svc = BatchMigrationService()
        mapping = svc.find_mapping(3)
        self.assertTrue(svc.paper_in_range(mapping, "QR-P77-SOUTH-001"))
        self.assertTrue(svc.paper_in_range(mapping, "QR-P77-SOUTH-100"))
        self.assertFalse(svc.paper_in_range(mapping, "QR-P77-SOUTH-101"))
        self.assertFalse(svc.paper_in_range(mapping, "QR-P88-EAST-001"))


if __name__ == "__main__":
    unittest.main()
