"""Offline tests for QR login API and /skdlogin command flow."""

import asyncio
from importlib import import_module
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _build_astrbot_stubs() -> dict[str, ModuleType]:
    astrbot = ModuleType("astrbot")
    astrbot_api = ModuleType("astrbot.api")
    astrbot_api.logger = Mock()
    astrbot_api.AstrBotConfig = dict

    msg_comp = ModuleType("astrbot.api.message_components")
    msg_comp.Plain = lambda text: ("plain", text)
    msg_comp.Image = SimpleNamespace(fromBytes=lambda data: ("image", data))

    event_mod = ModuleType("astrbot.api.event")
    event_mod.AstrMessageEvent = object
    event_mod.filter = SimpleNamespace(command=lambda _name: (lambda fn: fn))

    class _MessageChain:
        def __init__(self):
            self.parts = []

        def message(self, text: str):
            self.parts.append(text)
            return self

    event_mod.MessageChain = _MessageChain

    star_mod = ModuleType("astrbot.api.star")

    class _Star:
        def __init__(self, context):
            self.context = context

    star_mod.Context = object
    star_mod.Star = _Star
    star_mod.register = lambda *_a, **_kw: (lambda cls: cls)

    core_mod = ModuleType("astrbot.core")
    core_star = ModuleType("astrbot.core.star")
    core_config = ModuleType("astrbot.core.star.config")
    core_config.put_config = lambda **_kw: None
    core_filter = ModuleType("astrbot.core.star.filter")
    core_perm = ModuleType("astrbot.core.star.filter.permission")
    core_perm.PermissionType = object

    return {
        "astrbot": astrbot,
        "astrbot.api": astrbot_api,
        "astrbot.api.message_components": msg_comp,
        "astrbot.api.event": event_mod,
        "astrbot.api.star": star_mod,
        "astrbot.core": core_mod,
        "astrbot.core.star": core_star,
        "astrbot.core.star.config": core_config,
        "astrbot.core.star.filter": core_filter,
        "astrbot.core.star.filter.permission": core_perm,
    }


def _load_modules():
    with patch.dict(sys.modules, _build_astrbot_stubs()):
        api_mod = import_module(f"{ROOT.name}.skland_api")
        main_mod = import_module(f"{ROOT.name}.main")
    return api_mod, main_mod


api_module, main_module = _load_modules()


class _FakeEvent:
    def __init__(self, *, user_id="u1", user_name="测试用户", group_id=None):
        self._user_id = user_id
        self._user_name = user_name
        self.message_obj = SimpleNamespace(group_id=group_id)
        self.unified_msg_origin = f"umo:{group_id or user_id}"

    def get_sender_id(self):
        return self._user_id

    def get_sender_name(self):
        return self._user_name

    def get_platform_name(self):
        return "qq"

    def plain_result(self, text: str):
        return ("plain_result", text)

    def chain_result(self, chain: list):
        return ("chain_result", chain)


class QRLoginAPITests(unittest.IsolatedAsyncioTestCase):
    async def test_create_and_poll_qr_login_success(self):
        api = api_module.SklandAPI()
        api._request = AsyncMock(side_effect=[
            {"status": 0, "data": {"scanId": "sid-1", "scanUrl": "https://scan.example/1", "enableScanAppList": []}},
            {"status": 100, "data": {}},
            {"status": 101, "data": {}},
            {"status": 0, "data": {"scanCode": "code-1"}},
            {"status": 0, "data": {"token": "hg-token-1"}},
        ])
        api._sleep = AsyncMock()

        session = await api.create_qr_login()
        self.assertEqual(session.scan_id, "sid-1")
        self.assertEqual(session.scan_url, "https://scan.example/1")

        token = await api.poll_qr_login_token(session.scan_id, timeout=10, interval=0.01)
        self.assertEqual(token, "hg-token-1")

    async def test_poll_qr_login_failure_timeout_and_cancel(self):
        api = api_module.SklandAPI()

        # Expired / cancelled by user on app
        api._request = AsyncMock(return_value={"status": 3, "msg": "二维码已过期"})
        with self.assertRaisesRegex(Exception, "二维码已过期"):
            await api.poll_qr_login_token("sid-expired", timeout=5, interval=0.01)

        # Cancelled locally via cancel_event
        cancel = asyncio.Event()
        cancel.set()
        self.assertIsNone(await api.poll_qr_login_token("sid-cancel", timeout=5, interval=0.01, cancel_event=cancel))

        # Timeout
        api._request = AsyncMock(return_value={"status": 100, "data": {}})
        with self.assertRaises(TimeoutError):
            await api.poll_qr_login_token("sid-timeout", timeout=0.02, interval=0.01)

    async def test_get_authorization_guards_missing_code(self):
        api = api_module.SklandAPI()
        api.get_device_id = AsyncMock(return_value="did-1")
        api._request = AsyncMock(return_value={"status": 0, "data": {}})
        with self.assertRaisesRegex(Exception, "缺少 code"):
            await api.get_authorization("token-x")


class SkdLoginCommandTests(unittest.IsolatedAsyncioTestCase):
    def _make_plugin(self):
        plugin = main_module.SklandPlugin(context=SimpleNamespace(), config={})
        kv: dict = {}

        async def get_kv(key, default=None):
            return kv.get(key, default)

        async def put_kv(key, value):
            kv[key] = value

        plugin.get_kv_data = get_kv
        plugin.put_kv_data = put_kv
        return plugin, kv

    async def _collect(self, agen):
        items = []
        async for item in agen:
            items.append(item)
        return items

    async def test_group_blocked_and_private_token_preserved(self):
        plugin, kv = self._make_plugin()
        plugin.api.do_full_sign_in = AsyncMock(
            return_value=(
                [api_module.SignInResult(True, "明日方舟", "博士", "官服", ["龙门币 × 2000"], uid="1001")],
                "博士",
            )
        )

        # Group call (with or without token) remains blocked
        for arg in ("", "secret-token"):
            out = await self._collect(plugin.skdlogin(_FakeEvent(group_id="g1"), arg))
            self.assertEqual(len(out), 1)
            self.assertIn("请在私聊中使用此命令登录", out[0][1])

        # Private call with token keeps original behavior
        out = await self._collect(plugin.skdlogin(_FakeEvent(user_id="u1"), "my-token"))
        self.assertEqual(out[0][1], "正在登录并签到，请稍候...")
        self.assertIn("登录成功！", out[1][1])
        self.assertIn("UID：1001", out[1][1])
        self.assertEqual(kv["users"]["u1"]["token"], "my-token")

    async def test_private_qr_login_sends_qr_with_token_guide_and_binds(self):
        plugin, kv = self._make_plugin()
        plugin.api.create_qr_login = AsyncMock(
            return_value=api_module.QRLoginSession("sid-9", "https://scan.example/9")
        )
        plugin.api.poll_qr_login_token = AsyncMock(return_value="scanned-token")
        plugin.api.do_full_sign_in = AsyncMock(
            return_value=(
                [api_module.SignInResult(True, "明日方舟", "博士", "官服", ["龙门币 × 2000"], uid="1002")],
                "博士",
            )
        )

        out = await self._collect(plugin.skdlogin(_FakeEvent(user_id="u2"), ""))
        self.assertEqual(out[0][0], "chain_result")
        qr_plain, image_part, token_plain = out[0][1]
        self.assertIn("森空岛", qr_plain[1])
        self.assertIn("2 分钟", qr_plain[1])
        self.assertEqual(image_part[0], "image")
        self.assertTrue(image_part[1].startswith(b"\x89PNG"))
        self.assertIn("/skdlogin <content>", token_plain[1])

        self.assertIn("扫码确认成功", out[1][1])
        self.assertIn("登录成功！", out[2][1])
        self.assertIn("UID：1002", out[2][1])
        self.assertEqual(kv["users"]["u2"]["token"], "scanned-token")

    async def test_token_login_cancels_pending_qr_polling_silently(self):
        plugin, kv = self._make_plugin()
        plugin.api.create_qr_login = AsyncMock(
            return_value=api_module.QRLoginSession("sid-pending", "https://scan.example/p")
        )
        qr_started = asyncio.Event()

        async def slow_poll(_scan_id, cancel_event=None, **_kwargs):
            qr_started.set()
            await cancel_event.wait()
            return None

        plugin.api.poll_qr_login_token = slow_poll
        plugin.api.do_full_sign_in = AsyncMock(
            return_value=(
                [api_module.SignInResult(True, "明日方舟", "博士", "官服", uid="1003")],
                "博士",
            )
        )

        qr_task = asyncio.create_task(self._collect(plugin.skdlogin(_FakeEvent(user_id="u3"), "")))
        await qr_started.wait()

        token_out = await self._collect(plugin.skdlogin(_FakeEvent(user_id="u3"), "manual-token"))
        qr_out = await qr_task

        self.assertIn("登录成功！", token_out[-1][1])
        # Old QR session emitted only the initial QR prompt and exited silently once cancelled
        self.assertEqual(len(qr_out), 1)
        self.assertEqual(qr_out[0][0], "chain_result")
        self.assertEqual(kv["users"]["u3"]["token"], "manual-token")

    async def test_qr_create_failure_falls_back_to_token_guide(self):
        plugin, _ = self._make_plugin()
        plugin.api.create_qr_login = AsyncMock(side_effect=Exception("网络错误"))

        out = await self._collect(plugin.skdlogin(_FakeEvent(user_id="u4"), ""))
        self.assertEqual(len(out), 1)
        self.assertIn("生成登录二维码失败", out[0][1])
        self.assertIn("/skdlogin <content>", out[0][1])
