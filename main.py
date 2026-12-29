"""
AstrBot Plugin - 森空岛签到 (Skland Sign-In)

Commands:
- skd (group): Show sign-in status for all bound users in the group
- skd (private): Show user's own sign-in status
- skdlogin (private): Login with QR code or token and immediately sign in
- skdlogout (private): Logout and remove token
- skdusers (all): Show users and stats 

Config (AstrBot plugin config):
- auto_sign_enabled: 自动签到开关
- auto_sign_hour: 自动签到时间（小时，0-23）
- show_player_name: 显示玩家昵称（否则显示QQ昵称）
- sign_message_style: 私聊签到回执样式（详细 / 紧凑）
- show_game_uid: 在私聊回执中显示每个角色的游戏 UID
- auto_sign_delay: 签到延时
- max_users: 最大用户数量
"""

from datetime import datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from astrbot.core.star.filter.permission import PermissionType
import astrbot.api.message_components as Comp
from astrbot.api import logger, AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter, MessageChain
from astrbot.api.star import Context, Star, register
from astrbot.core.star.config import put_config
import asyncio, random

from .sign_report import format_sign_report
from .skland_api import SignInResult, SklandAPI

PLUGIN_NAME = "astrbot_plugin_skland"


class UserLimitReached(Exception):
    """当前没有可用的绑定名额。"""


@register(PLUGIN_NAME, "AstrBot", "森空岛自动签到插件", "1.6.0")
class SklandPlugin(Star):
    """森空岛签到插件"""

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.api = SklandAPI(max_retries=3)
        self.scheduler = AsyncIOScheduler()
        # 所有账号共用一个 KV 键，只在读写绑定和切换登录会话时加锁。
        self._users_lock = asyncio.Lock()
        self._login_cancel_events: dict[str, asyncio.Event] = {}
        self._init_config()

    def _init_config(self):
        """注册后台配置项"""
        put_config(
            namespace=PLUGIN_NAME,
            name="自动签到开关",
            key="auto_sign_enabled",
            value=True,
            description="开启后，将在指定时间自动为所有已注册用户签到，并私发结果"
        )
        put_config(
            namespace=PLUGIN_NAME,
            name="自动签到时间（小时）",
            key="auto_sign_hour",
            value=1,
            description="自动签到执行的小时（0-23），默认凌晨1点"
        )
        put_config(
            namespace=PLUGIN_NAME,
            name="显示玩家名称",
            key="show_player_name",
            value=True,
            description="开启后，将在签到结果中显示森空岛昵称，否则显示QQ昵称"
        )
        put_config(
            namespace=PLUGIN_NAME,
            name="签到消息样式",
            key="sign_message_style",
            value="详细",
            description="私聊回执使用详细（按游戏分组）或紧凑（每个角色一行）排版"
        )
        put_config(
            namespace=PLUGIN_NAME,
            name="显示角色 UID",
            key="show_game_uid",
            value=True,
            description="在私聊回执中显示每个游戏角色的 UID，不影响群聊统计"
        )
        put_config(
            namespace=PLUGIN_NAME,
            name="自动签到的延迟",
            key="auto_sign_delay",
            value=10,
            description="开启后，将在签到时进行向后随机延迟（随机范围 0 至 设定的秒数）"
        )
        put_config(
            namespace=PLUGIN_NAME,
            name="最大用户数",
            key="max_users",
            value=10,
            description="允许绑定的最大用户数量，0表示无限制"
        )

    def _get_config(self) -> dict:
        """获取当前配置"""
        return {
            "auto_sign_enabled": self.config.get("auto_sign_enabled", True),
            "auto_sign_hour": self.config.get("auto_sign_hour", 1),
            "show_player_name": self.config.get("show_player_name", True),
            "sign_message_style": self.config.get("sign_message_style", "详细"),
            "show_game_uid": self.config.get("show_game_uid", True),
            "auto_sign_delay": self.config.get("auto_sign_delay", 10),
            "max_users": self.config.get("max_users", 10),
        }

    async def initialize(self):
        """插件初始化"""
        logger.info("森空岛签到插件已加载")
        config = self._get_config()
        if config.get("auto_sign_enabled", False):
            hour = config.get("auto_sign_hour", 1)
            self._start_auto_sign_job(hour)
        if not self.scheduler.running:
            self.scheduler.start()

    async def terminate(self):
        """插件卸载"""
        for cancel_event in self._login_cancel_events.values():
            cancel_event.set()
        self._login_cancel_events.clear()
        if self.scheduler.running:
            self.scheduler.shutdown()
        await self.api.close()
        logger.info("森空岛签到插件已卸载")

    # ==================== Auto Sign-In ====================

    def _start_auto_sign_job(self, hour: int = 1):
        """启动自动签到定时任务"""
        hour = max(0, min(23, hour))
        trigger = CronTrigger(hour=hour, minute=0)
        try:
            self.scheduler.remove_job("skland_auto_sign")
        except Exception:
            pass

        self.scheduler.add_job(
            self._auto_sign_all_users,
            trigger=trigger,
            id="skland_auto_sign",
            misfire_grace_time=3600,
        )
        logger.info(f"森空岛自动签到任务已启动，每天 {hour:02d}:00 执行")

    async def _auto_sign_all_users(self):
        """为所有已注册用户执行自动签到"""
        config = self._get_config()
        if not config.get("auto_sign_enabled", False):
            logger.info("自动签到已关闭，跳过执行")
            return

        logger.info("开始执行自动签到...")
        users = await self.get_kv_data("users", {})
        if not users:
            logger.info("没有已注册的用户，跳过自动签到")
            return
        
        # 自动签到的最大随机延时时间
        max_delay = config.get("auto_sign_delay", 10)

        for user_id, user_data in list(users.items()):
            # 随机延时的核心代码
            if max_delay > 0:
                delay = random.uniform(0, max_delay)
                logger.info(f"处理下一个用户前等待 {delay:.2f} 秒")
                await asyncio.sleep(delay)
            
            if "token" not in user_data:
                continue

            try:
                token = user_data["token"]
                results, nickname = await self.api.do_full_sign_in(token)

                current = await self._save_sign_status(user_id, user_data, results)
                if current is None:
                    continue

                # 构建消息
                message = self._format_sign_status(results, current.get("last_username", ""))
                await self._send_private_message(user_id, current, message)
                logger.info(f"用户 {user_id} ({nickname}) 自动签到完成")
            except Exception as e:
                logger.error(f"用户 {user_id} 自动签到失败: {e}")
                message = f"⚠️ 自动签到失败\n错误: {str(e)}\n请使用 /skdlogin 重新登录"
                await self._send_private_message(user_id, user_data, message)

        logger.info("自动签到执行完毕")

    async def _send_private_message(self, user_id: str, user_data: dict, message: str):
        """使用统一会话ID发送私聊消息"""
        try:
            umo = user_data.get("umo")
            if not umo:
                logger.warning(f"用户 {user_id} 没有统一会话ID，无法发送私聊消息")
                return

            message_chain = MessageChain().message(message)
            await self.context.send_message(umo, message_chain)
            logger.info(f"已发送私聊消息给用户 {user_id}")
        except Exception as e:
            logger.error(f"发送私聊消息失败: {e}")

    # ==================== Helpers ====================

    def _format_sign_status(self, results: list[SignInResult], sender_name: str) -> str:
        config = self._get_config()
        return format_sign_report(
            results,
            report_date=datetime.now().date(),
            style=config["sign_message_style"],
            show_uid=config["show_game_uid"],
            show_player_name=config["show_player_name"],
            sender_name=sender_name,
        )

    @staticmethod
    def _sign_dates(results: list[SignInResult]) -> dict[str, str]:
        games = {"明日方舟": "arknights", "终末地": "endfield"}
        today = datetime.now().strftime("%Y-%m-%d")
        return {games[r.game]: today for r in results if r.game in games and r.signed_today}

    async def _save_sign_status(
        self,
        user_id: str,
        binding: dict,
        results: list[SignInResult],
        *,
        nickname: str | None = None,
        sender_name: str | None = None,
    ) -> dict | None:
        """只更新原绑定的签到信息，避免旧的签到结果恢复或覆盖已变更的账号。"""
        async with self._users_lock:
            users = await self.get_kv_data("users", {})
            current = users.get(user_id)
            if (
                not current
                or current.get("token") != binding.get("token")
                or current.get("bound_at") != binding.get("bound_at")
            ):
                return None
            current.setdefault("last_sign", {}).update(self._sign_dates(results))
            if nickname is not None:
                current["nickname"] = nickname
            if sender_name is not None:
                current["last_username"] = sender_name
            await self.put_kv_data("users", users)
            return current

    async def _get_users_for_login(self, user_id: str) -> dict:
        users = await self.get_kv_data("users", {})
        max_users = self._get_config()["max_users"]
        if user_id not in users and max_users > 0 and len(users) >= max_users:
            raise UserLimitReached(f"❌ 绑定失败：已达到最大用户数限制（{max_users}个）\n请联系管理员调整配置")
        return users

    def _cancel_pending_login(self, user_id: str) -> None:
        """同一用户仅保留最新一次登录。"""
        pending = self._login_cancel_events.pop(user_id, None)
        if pending is not None:
            pending.set()

    def _build_qr_png(self, content: str) -> bytes:
        """在内存中生成登录二维码 PNG 字节"""
        from io import BytesIO

        import qrcode

        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=2,
        )
        qr.add_data(content)
        qr.make(fit=True)

        image = qr.make_image(fill_color="black", back_color="white")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def _token_login_guide(self) -> str:
        return (
            "1. 登录 鹰角网络通行证 后，打开 (https://web-api.hypergryph.com/account/info/hg) 记下 content 字段的值（推荐）。\n"
            "   或者登录 森空岛网页版 (https://www.skland.com/) 后，\n"
            "   打开 (https://web-api.skland.com/account/info/hg) 记下 content 字段的值。\n"
            "   请复制类似这样的段落，content字段示例：N6QKb2C3d4A1b2C3d4，如果其中包含符号也一起复制\n"
            "2. 使用方法:\n"
            "   /skdlogin <content>"
        )

    async def _bind_and_sign_in(
        self,
        event: AstrMessageEvent,
        user_id: str,
        user_name: str,
        token: str,
        cancel_event: asyncio.Event,
    ) -> list[SignInResult] | None:
        results, nickname = await self.api.do_full_sign_in(token)
        user_data = {
            "token": token,
            "nickname": nickname,
            "last_username": user_name,
            "last_sign": self._sign_dates(results),
            "bound_at": datetime.now().isoformat(),
            "platform_name": event.get_platform_name(),
            "umo": event.unified_msg_origin,  # 保存统一会话ID
        }
        async with self._users_lock:
            if cancel_event.is_set():
                return None
            # 扫码、签到期间其他用户可能已用完名额，复查和写入必须在同一把锁内。
            users = await self._get_users_for_login(user_id)
            if cancel_event.is_set():
                return None
            await self.put_kv_data("users", {**users, user_id: user_data})
        return results

    # ==================== Commands ====================

    @filter.command("skdhelp")
    async def skdhelp(self, event: AstrMessageEvent):
        """森空岛签到插件帮助"""
        yield event.plain_result(
            "森空岛签到插件帮助\n"
            "1. 私聊机器人发送 /skdlogin 扫码登录，或发送 /skdlogin <token> 登录并签到\n"
            "2. 私聊机器人发送/skdlogout 登出\n"
            "3. /skd 查看签到状态"
        )
    
    # @filter.event_message_type(filter.EventMessageType.PRIVATE_MESSAGE)
    @filter.command("skdlogin")
    async def skdlogin(self, event: AstrMessageEvent, token: str = ""):
        # 验证是否在群内登录 如果是 则提示用户撤回消息且在私聊中使用
        group_id = getattr(event.message_obj, "group_id", None)
        user_name = event.get_sender_name()
        if group_id:
            yield event.plain_result(" 请在私聊中使用此命令登录\n为保护隐私，请将发送在群内的登录消息撤回")
            return
        
        user_id = event.get_sender_id()
        token = token.strip()
        cancel_event = asyncio.Event()
        try:
            async with self._users_lock:
                self._cancel_pending_login(user_id)
                self._login_cancel_events[user_id] = cancel_event
            await self._get_users_for_login(user_id)
            if cancel_event.is_set():
                return

            if not token:
                try:
                    session = await self.api.create_qr_login()
                    if cancel_event.is_set():
                        return
                    qr_png = self._build_qr_png(session.scan_url)
                    prompt = event.chain_result([
                        Comp.Plain("请本人使用森空岛、明日方舟或终末地 App 扫码确认登录，二维码约 2 分钟内有效。\n"),
                        Comp.Image.fromBytes(qr_png),
                        Comp.Plain(f"\n也可以直接获取token登录，方法如下:\n{self._token_login_guide()}"),
                    ])
                except Exception as e:
                    if not cancel_event.is_set():
                        logger.error(f"生成登录二维码失败: {e}")
                        yield event.plain_result(
                            f"生成登录二维码失败（{e}），你也可以先获取token登录，方法如下:\n"
                            f"{self._token_login_guide()}"
                        )
                    return

                yield prompt
                if cancel_event.is_set():
                    return
                try:
                    token = await self.api.poll_qr_login_token(session.scan_id, cancel_event=cancel_event)
                except TimeoutError:
                    if not cancel_event.is_set():
                        yield event.plain_result(
                            "二维码登录超时，请重新发送 /skdlogin 获取新二维码，或直接发送 /skdlogin <content> 登录"
                        )
                    return
                if token is None or cancel_event.is_set():
                    return

                # 等待扫码时名额可能已满，避免再发起一次无效的签到。
                await self._get_users_for_login(user_id)
                if cancel_event.is_set():
                    return
                yield event.plain_result("扫码确认成功，正在登录并签到，请稍候...")
            else:
                yield event.plain_result("正在登录并签到，请稍候...")

            if cancel_event.is_set():
                return
            results = await self._bind_and_sign_in(event, user_id, user_name, token, cancel_event)
            if results is not None and not cancel_event.is_set():
                yield event.plain_result(f"登录成功！\n{self._format_sign_status(results, user_name)}")
        except UserLimitReached as e:
            if not cancel_event.is_set():
                yield event.plain_result(str(e))
        except Exception as e:
            if not cancel_event.is_set():
                logger.error(f"skdlogin失败: {e}")
                yield event.plain_result(f"登录失败: {e}")
        finally:
            if self._login_cancel_events.get(user_id) is cancel_event:
                del self._login_cancel_events[user_id]

    # @filter.event_message_type(filter.EventMessageType.PRIVATE_MESSAGE)
    @filter.command("skdlogout")
    async def skdlogout(self, event: AstrMessageEvent):
        # 验证是否在群内登出 如果是 则提示用户撤回消息且在私聊中使用
        group_id = getattr(event.message_obj, "group_id", None)
        if group_id:
            yield event.plain_result(" 请在私聊中使用此命令登出\n为保护隐私，请将发送在群内的登出消息撤回")
            return
        
        user_id = event.get_sender_id()
        async with self._users_lock:
            self._cancel_pending_login(user_id)
            users = await self.get_kv_data("users", {})
            was_bound = user_id in users
            if was_bound:
                del users[user_id]
                await self.put_kv_data("users", users)
        yield event.plain_result("已退出登录并清除绑定信息" if was_bound else "您尚未绑定森空岛账号")

    @filter.command("skdusers")
    async def skdusers(self, event: AstrMessageEvent):
        """查询当前注册用户数量"""
        
        users = await self.get_kv_data("users", {})
        groups = await self.get_kv_data("groups", {})
        config = self._get_config()
        max_users = config.get("max_users", 10)
        
        # 计算群聊分布
        group_stats = []
        for group_id, user_ids in groups.items():
            if user_ids:
                group_name = group_id  # 这里可以尝试获取群名称，如果可能的话
                group_stats.append(f"  • 群 {group_name}: {len(user_ids)} 人")
        
        # 计算在线用户（最近7天有登录的用户）
        online_users = 0
        for user_data in users.values():
            if user_data.get("last_sign"):
                online_users += 1
        
        # 构建统计信息
        lines = [
            "📊 森空岛签到用户统计",
            "═══════════════════",
            f"📝 总注册用户: {len(users)} 人",
            # f"📈 今日活跃: {online_users} 人",
            f"📉 未签到用户: {len(users) - online_users} 人",
        ]
        
        # 检查管理员
        if event.is_admin():
            if max_users > 0:
                remaining = max(0, max_users - len(users))
                lines.append(f"🎯 最大限制: {max_users} 人")
                lines.append(f"🆓 剩余名额: {remaining} 人")
            
            # 限定私信查看
            if not getattr(event.message_obj, "group_id", None):
                # 添加群聊分布
                if group_stats:
                    lines.append("\n📌 群聊分布（仅代表群内同玩的数量）:")
                    lines.extend(group_stats)
                # 添加用户列表（如果用户数不多）
                if len(users) <= 20:
                    lines.append("\n👤 用户列表:")
                    for user_id, user_data in users.items():
                        nickname = user_data.get("nickname") or user_data.get("last_username", "未知")
                        last_sign = list(user_data.get("last_sign", {}).values())[-1] if user_data.get("last_sign") else "未签到"
                        lines.append(f"  • {nickname} (最后签到: {last_sign})")
                else:
                    lines.append(f"\n💡 用户数过多，不显示详细列表")
            else:
                lines.append(f"\n💡 如需查看详细用户列表请私信")
        yield event.plain_result("\n".join(lines))

    @filter.command("skd")
    async def skd(self, event: AstrMessageEvent):
        """群聊显示群成员签到状态，私聊显示自己"""
        user_id = event.get_sender_id()
        user_name = event.get_sender_name()
        group_id = getattr(event.message_obj, "group_id", None)
        is_group = bool(group_id)
        users_data = await self.get_kv_data("users", {})

        if is_group: # 群聊模式
            # 如果发送者已绑定，自动添加到该群
            if user_id in users_data:
                groups = await self.get_kv_data("groups", {})
                if group_id not in groups:
                    groups[group_id] = []
                if user_id not in groups[group_id]:
                    groups[group_id].append(user_id)
                    await self.put_kv_data("groups", groups)
            
            message_lines = [" 森空岛签到统计", "═══════════════", "方舟 | 终末 | 昵称", "-----------------"]
            group_users = (await self.get_kv_data("groups", {})).get(group_id, [])
            for uid in group_users:
                user_data = users_data.get(uid)
                if not user_data:
                    continue
                try:
                    results, nickname = await self.api.do_full_sign_in(user_data["token"])
                    
                    user_data = await self._save_sign_status(
                        uid, user_data, results,
                        nickname=nickname,
                        sender_name=user_name if uid == user_id else None,
                    )
                    if user_data is None:
                        continue
                    if not nickname or not nickname.strip() or not self.config.get("show_player_name", True):
                        nickname = (user_data.get("last_username") or "").strip() or "(未知)"

                    ak_icon = "✅" if user_data.get("last_sign", {}).get("arknights") else "❌"
                    ef_icon = "✅" if user_data.get("last_sign", {}).get("endfield") else "❌"
                    message_lines.append(f" {ak_icon} | {ef_icon} | {nickname}")
                except Exception:
                    message_lines.append(" ⚠️ | ⚠️ | (Error)")
            yield event.plain_result("\n".join(message_lines))
        else: # 私聊模式
            user_data = users_data.get(user_id)
            if not user_data:
                yield event.plain_result("你还未绑定账号，请使用 /skdlogin 扫码登录，或发送 /skdlogin <token>")
                return
            try:
                results, _ = await self.api.do_full_sign_in(user_data["token"])
                response = self._format_sign_status(results, user_name)
                yield event.plain_result(response)
            except Exception as e:
                yield event.plain_result(f"查询失败: {str(e)}")
