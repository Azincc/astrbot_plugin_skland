"""Plain-text sign-in receipts for private messages."""

from datetime import date

from .skland_api import SignInResult


def _status_lines(result: SignInResult) -> list[str]:
    if result.success:
        lines = ["✅ 签到成功"]
        if result.awards:
            lines.append("奖励：" + "、".join(result.awards))
        return lines
    if result.signed_today:
        return ["☑️ 今日已签到"]
    return ["❌ 签到失败", f"原因：{result.error or '未知原因'}"]


def format_sign_report(
    results: list[SignInResult],
    *,
    report_date: date,
    style: str,
    show_uid: bool,
    show_player_name: bool,
    sender_name: str,
) -> str:
    lines = [f"森空岛每日签到 · {report_date:%Y-%m-%d}"]
    if not results:
        return "\n".join([*lines, "没有绑定游戏"])

    # 保留绑定列表的顺序；同游戏、同昵称甚至缺少 UID 的角色也不要合并。
    by_game: dict[str, list[SignInResult]] = {}
    for result in results:
        by_game.setdefault(result.game, []).append(result)

    compact = style == "紧凑"
    for game, roles in by_game.items():
        if not compact:
            lines.extend(["", f"【{game}】"])
        for index, role in enumerate(roles):
            name = (role.nickname or "").strip()
            if not show_player_name or not name or name == "Unknown":
                name = (sender_name or "").strip()
            identity = name or "未知昵称"
            region = role.server_name or role.channel
            if region and region != "Unknown":
                identity += f"（{region}）"
            uid = f"UID：{role.uid or '未提供'}"
            status = _status_lines(role)
            if compact:
                fields = [game, identity]
                if show_uid:
                    fields.append(uid)
                lines.append("｜".join([*fields, *status]))
            else:
                if index:
                    lines.append("")
                lines.append(identity)
                if show_uid:
                    lines.append(uid)
                lines.extend(status)
    return "\n".join(lines)
