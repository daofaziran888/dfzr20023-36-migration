"""跨模块业务链路测试 — 海洋牧场监测管理平台。"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


class MarineRanchTests(unittest.TestCase):
    """测试必须覆盖所有模块，至少10条跨模块业务断言。"""

    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        db_path = str(Path(cls.tempdir.name) / "workbench.sqlite3")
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

    # ==================== 基础路由与健康检查 ====================

    def test_01_health(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertGreater(data["modules"], 0)

    def test_02_overview(self):
        resp = self.client.get("/api/overview")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("cards", data)
        self.assertIn("modules", data)
        self.assertGreater(len(data["modules"]), 0)

    # ==================== CRUD 模块测试 ====================

    def test_03_aquafarm_list(self):
        resp = self.client.get("/api/aquafarm")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertGreater(data["total"], 0)
        self.assertIn("海域编号", data["items"][0])

    def test_04_aquafarm_create_with_validation(self):
        # 海域编号格式错误
        resp = self.client.post("/api/aquafarm", json={
            "values": {"海域编号": "INVALID", "养殖品种": "大黄鱼", "投放密度": "10尾/m³"}
        })
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertIn("海域编号需为AQUA-XXX", data["message"])

    def test_05_aquafarm_create_duplicate(self):
        # 尝试重复创建已存在的海域编号
        resp = self.client.post("/api/aquafarm", json={
            "values": {"海域编号": "AQUA-001", "养殖品种": "黄鱼", "投放密度": "5尾/m³"}
        })
        data = resp.json()
        self.assertFalse(data["ok"])

    def test_06_aquafarm_create_valid(self):
        resp = self.client.post("/api/aquafarm", json={
            "values": {
                "海域编号": "AQUA-099", "养殖品种": "多宝鱼", "投放密度": "8尾/m³",
                "面积": "3.0公顷", "负责人": "测试员", "建区日期": "2026-11-20"
            }
        })
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIsNotNone(data["entry"])
        # 跨模块验证：新创建的记录应该在列表中
        list_resp = self.client.get("/api/aquafarm?养殖品种=多宝鱼")
        self.assertEqual(list_resp.json()["total"], 1)

    # ==================== 水质检测业务校验 ====================

    def test_07_water_test_ph_validation(self):
        # pH超出范围
        resp = self.client.post("/api/water_test", json={
            "values": {"监测点位": "TEST-A", "pH值": "15.0", "溶解氧": "6.0mg/L"}
        })
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertIn("pH值必须在0-14之间", data["message"])

    def test_08_water_test_create_auto_abnormal(self):
        # 低pH低溶解氧应自动标记为abnormal
        resp = self.client.post("/api/water_test", json={
            "values": {
                "监测点位": "TEST-LOW", "pH值": "5.5", "溶解氧": "3.0mg/L",
                "氨氮浓度": "0.80mg/L", "水温": "25℃", "采样日期": "2026-11-20", "检测员": "李敏"
            }
        })
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["entry"]["abnormal"])

    # ==================== 投喂记录与跨模块关联 ====================

    def test_09_feed_log_cross_module_zone_validation(self):
        # 投喂记录要求投喂区域存在
        resp = self.client.post("/api/feed_log", json={
            "values": {
                "饲料类型": "颗粒饲料", "投喂量": "50kg", "投喂时间": "2026-11-20 07:00",
                "投喂区域": "NONEXIST-ZONE"
            }
        })
        data = resp.json()
        self.assertFalse(data["ok"])
        self.assertIn("未在养殖区登记中找到", data["message"])

    def test_10_feed_log_create_valid(self):
        resp = self.client.post("/api/feed_log", json={
            "values": {
                "饲料类型": "膨化配合饲料", "投喂量": "100kg", "投喂时间": "2026-11-20 07:00",
                "投喂区域": "AQUA-001", "操作员": "测试员"
            }
        })
        data = resp.json()
        self.assertTrue(data["ok"])

    # ==================== 鱼苗投放业务规则 ====================

    def test_11_fry_batch_validation(self):
        # 检疫编号格式错误
        resp = self.client.post("/api/fry_batch", json={
            "values": {
                "鱼苗品种": "大黄鱼", "投放数量": 10000, "来源苗场": "宁德育苗中心",
                "检疫编号": "INVALID-CERT"
            }
        })
        data = resp.json()
        self.assertFalse(data["ok"])

    def test_12_fry_batch_auto_survival(self):
        # 自动计算存活预估
        resp = self.client.post("/api/fry_batch", json={
            "values": {
                "鱼苗品种": "大黄鱼", "投放数量": 20000, "来源苗场": "宁德育苗中心",
                "检疫编号": "FRY-TEST-20261120"
            }
        })
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIn("存活预估", data["entry"])
        # 存活预估应该自动计算
        self.assertTrue(data["entry"]["存活预估"].endswith("%"))

    # ==================== 收获批次预测联动 ====================

    def test_13_harvest_predict_cross_module(self):
        # 根据鱼苗存活预估预测收货规格
        resp = self.client.get("/api/cross/harvest/predict/AQUA-001")
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIsNotNone(data.get("prediction"))
        self.assertIn("survival_rate", data["prediction"])

    def test_14_harvest_create(self):
        resp = self.client.post("/api/harvest", json={
            "values": {
                "收获日期": "2026-12-25", "养殖区": "AQUA-001", "出塘规格": "500g/尾",
                "总重量": "10000kg", "收购商": "测试收购商", "质量等级": "一级", "操作员": "测试员"
            }
        })
        data = resp.json()
        self.assertTrue(data["ok"])

    # ==================== 跨模块饲料库存查询 ====================

    def test_15_feed_availability_cross_module(self):
        resp = self.client.get("/api/cross/feed/availability?feed_type=膨化配合饲料")
        data = resp.json()
        self.assertTrue(data["ok"])
        avail = data.get("availability", {})
        self.assertIn("total_purchased_kg", avail)

    # ==================== 状态流转 ====================

    def test_16_aquafarm_status_transition(self):
        # 提交确认
        resp = self.client.post("/api/aquafarm/4/actions", json={"action": "提交确认"})
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "待确认")
        # 提交养殖区
        resp = self.client.post("/api/aquafarm/4/actions", json={"action": "提交养殖区"})
        self.assertTrue(resp.json()["ok"])
        self.assertEqual(resp.json()["entry"]["status"], "已确认")

    def test_17_water_test_status_transition(self):
        resp = self.client.post("/api/water_test/4/actions", json={"action": "提交确认"})
        self.assertTrue(resp.json()["ok"])
        resp = self.client.post("/api/water_test/4/actions", json={"action": "提交水质记录"})
        self.assertTrue(resp.json()["ok"])

    # ==================== 导出功能 ====================

    def test_18_export_csv(self):
        resp = self.client.get("/api/aquafarm/export")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp.headers["content-type"])

    # ==================== 其他模块基础功能 ====================

    def test_19_all_modules_listable(self):
        """验证所有20个模块都可列表。"""
        modules = [
            "aquafarm", "water_test", "feed_log", "fry_batch", "harvest",
            "equip_maint", "disease_ctrl", "env_observe", "schedule", "sale_contract",
            "ship_schedule", "env_assess", "trace_link", "patrol", "feed_purchase",
            "quality", "certificate", "parent_fish", "cost_calc", "audit_check"
        ]
        for mod in modules:
            with self.subTest(module=mod):
                resp = self.client.get(f"/api/{mod}")
                self.assertEqual(resp.status_code, 200, f"{mod} 列表失败")
                data = resp.json()
                self.assertIsInstance(data.get("total"), int)
                self.assertIsInstance(data.get("items"), list)

    def test_20_aquafarm_summary(self):
        resp = self.client.get("/api/cross/aquafarm/summary")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIn("total_zones", data)

    def test_21_harvest_predict_nonexistent_zone(self):
        resp = self.client.get("/api/cross/harvest/predict/NONEXISTENT")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["ok"])

    def test_22_feed_history(self):
        resp = self.client.get("/api/cross/feed/history/AQUA-001")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIn("feeds", data)