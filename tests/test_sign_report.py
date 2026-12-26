"""Offline regression tests. From the plugin directory: python -m unittest discover -s tests"""

from datetime import date
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
with patch.dict(sys.modules, {"astrbot.api": SimpleNamespace(logger=Mock())}):
    api_module = import_module(f"{ROOT.name}.skland_api")
    format_sign_report = import_module(f"{ROOT.name}.sign_report").format_sign_report
SignInResult = api_module.SignInResult


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.options = dict(report_date=date(2026, 12, 8), style="详细", show_uid=True,
                            show_player_name=True, sender_name="聊天昵称")
        self.roles = [
            SignInResult(True, "明日方舟", "博士", "官服", ["龙门币 × 2000"], uid="01000123"),
            SignInResult(False, "终末地", "管理员", "官服", error="请勿重复签到", uid="02000456", server_name="一区"),
            SignInResult(False, "终末地", "管理员", "官服", error="服务暂不可用", uid="02000789", server_name="二区"),
        ]

    def test_detailed_grouping_and_status(self):
        text = format_sign_report(self.roles, **self.options)
        self.assertEqual(text, "\n".join([
            "森空岛每日签到 · 2026-12-08", "", "【明日方舟】", "博士（官服）", "UID：01000123",
            "✅ 签到成功", "奖励：龙门币 × 2000", "", "【终末地】", "管理员（一区）", "UID：02000456",
            "☑️ 今日已签到", "", "管理员（二区）", "UID：02000789", "❌ 签到失败", "原因：服务暂不可用",
        ]))

    def test_options_are_independent(self):
        for style in ("详细", "紧凑"):
            for show_uid in (True, False):
                for show_name in (True, False):
                    with self.subTest(style=style, uid=show_uid, name=show_name):
                        options = dict(self.options, style=style, show_uid=show_uid, show_player_name=show_name)
                        text = format_sign_report(self.roles, **options)
                        self.assertEqual(text.count("UID："), 3 if show_uid else 0)
                        for role in self.roles:
                            self.assertEqual(role.uid in text, show_uid)
                            self.assertEqual(role.nickname in text, show_name)
                        self.assertEqual("聊天昵称" in text, not show_name)
                        self.assertEqual(text.count("☑️ 今日已签到"), 1)
                        self.assertEqual(text.count("原因：服务暂不可用"), 1)
                        self.assertEqual(text.count("奖励："), 1)
                        if style == "紧凑":
                            self.assertEqual(len(text.splitlines()), 4)  # header + every role
                        else:
                            self.assertEqual(text.count("【终末地】"), 1)

    def test_no_bindings_or_missing_fields(self):
        self.assertIn("没有绑定游戏", format_sign_report([], **self.options))
        missing = SignInResult(False, "终末地", "", "Unknown", error="没有角色数据")
        output = format_sign_report([missing], **self.options)
        self.assertIn("聊天昵称\nUID：未提供", output)
        self.assertIn("原因：没有角色数据", output)
        self.assertNotIn("Unknown", output)


class BindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_binding_uids_reach_results(self):
        api = api_module.SklandAPI()
        api.get_authorization = AsyncMock(return_value="test-auth")
        api.get_credential = AsyncMock(return_value=api_module.Credential("test-token", "test-cred"))
        api.get_device_id = AsyncMock(return_value="test-device")
        roles = [
            {"roleId": "0011", "nickname": "同名", "serverId": "1", "serverName": "一区"},
            {"roleId": 22, "nickname": "同名", "serverId": "2"},
        ]
        bindings = [
            {"appCode": "arknights", "bindingList": [{"uid": "0001", "nickName": "博士"}, {"uid": 2, "nickName": "小号"}]},
            {"appCode": "endfield", "bindingList": [{"uid": "parent-uid", "roles": roles}, {"uid": "no-roles", "roles": []}]},
        ]
        api._request = AsyncMock(side_effect=[
            {"code": 0, "data": {"list": bindings}},
            {"code": 0, "data": {"awards": [{"resource": {"name": "龙门币"}, "count": 10}]}},
            {"code": 1, "message": "重复签到"},
        ])
        ef_success = {"code": 0, "data": {"awardIds": [{"id": "item"}], "resourceInfoMap": {"item": {"name": "奖励甲", "count": 2}}}}
        client = SimpleNamespace(post=AsyncMock(side_effect=[
            SimpleNamespace(json=lambda: ef_success), SimpleNamespace(json=lambda: {"code": 1, "message": "维护中"}),
        ]))
        api._get_client = AsyncMock(return_value=client)
        results, _ = await api.do_full_sign_in("dummy")
        self.assertEqual([r.uid for r in results], ["0001", "2", "0011", "22", ""])
        self.assertEqual([r.nickname for r in results[:4]], ["博士", "小号", "同名", "同名"])
        self.assertEqual([r.signed_today for r in results], [True, True, True, False, False])
        self.assertEqual([r.awards for r in results], [["龙门币 × 10"], [], ["奖励甲 × 2"], [], []])
        self.assertEqual(results[2].server_name, "一区")
        self.assertEqual(results[3].error, "维护中")
        self.assertEqual(results[4].error, "没有角色数据")
        self.assertEqual([c.kwargs["headers"]["sk-game-role"] for c in client.post.await_args_list], ["3_0011_1", "3_22_2"])
