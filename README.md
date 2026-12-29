<img src="./logo.png" align="right" width="60" height="60" alt="森空岛签到图标">

# AstrBot Plugin - 森空岛签到

[![Build and Release](https://github.com/Azincc/astrbot_plugin_skland/actions/workflows/release.yml/badge.svg)](https://github.com/Azincc/astrbot_plugin_skland/actions/workflows/release.yml)

森空岛自动签到插件，支持明日方舟和终末地签到。

## 功能

- **skd** (群聊):        查看群内所有绑定用户的签到状态
- **skd** (私聊):        查看自己的签到状态
- **skdlogin** (私聊):   扫码或使用 token 登录并立即签到
- **skdlogout** (私聊):  登出并移除 token
- **skdusers** (全部):   查询用户统计，普通用户仅显示签到人数和名额

## 使用

### 方式一：扫码登录（推荐）

1. 私聊机器人发送 `/skdlogin`
2. 使用森空岛、明日方舟或终末地 App 扫描返回的二维码并确认（约 2 分钟内有效）
3. 确认成功后会自动绑定并执行一次签到

### 方式二：获取 Token 登录

1. 登录 [森空岛](https://www.skland.com/)
2. 访问 [森空岛/account/info/hg](https://web-api.skland.com/account/info/hg)
3. 找到返回的 JSON 中的 `{"content":"XXX"}`
4. 复制 `XXX` 部分，私聊发送 `/skdlogin XXX` 进行登录

登录成功后会自动执行一次签到，之后可以发送 `/skd` 查看签到状态。

### 签到消息设置

在 AstrBot 插件管理中打开「森空岛签到」的配置。每日自动签到私信、私聊 `/skd` 和 `/skdlogin` 成功后的签到回执使用同一套设置；群聊 `/skd` 仍只显示统计，不公开游戏 UID。

| 设置 | 默认值 | 效果 |
| --- | --- | --- |
| 签到消息样式 | 详细 | **详细**按游戏分组，分行显示角色、状态和奖励；**紧凑**将每个角色放在单独一行。 |
| 显示角色 UID | 开启 | 明日方舟显示各绑定账号的 UID；终末地显示每个角色自己的游戏 UID。接口未返回时标为「未提供」，不以父账号或其他角色的 UID 替代。关闭只隐藏 UID，不减少角色。 |
| 显示玩家名称 | 开启 | 开启显示各角色的昵称；关闭使用聊天昵称，不影响 UID 开关。 |

例如，同一个账号绑定了一个明日方舟角色和两个终末地角色，选择「紧凑」并开启 UID 后，私信类似这样（昵称与 UID 均为示例）：

```text
森空岛每日签到 · 2026-12-08
明日方舟｜博士（官服）｜UID：01000123｜✅ 签到成功｜奖励：龙门币 × 2000
终末地｜管理员（一区）｜UID：02000456｜☑️ 今日已签到
终末地｜管理员（二区）｜UID：02000789｜❌ 签到失败｜原因：服务暂不可用
```

## 安装

### 方式一：从 Release 下载

1. 前往 [Releases](https://github.com/Azincc/astrbot_plugin_skland/releases) 页面
2. 下载最新的 `astrbot_plugin_skland-vX.X.X.zip`
3. 解压到 AstrBot 的 `plugins` 目录

### 方式二：使用 Git

```bash
cd /path/to/astrbot/plugins
git clone https://github.com/Azincc/astrbot_plugin_skland.git
```

## 依赖

插件依赖已在 `requirements.txt` 中列出，AstrBot 会自动安装。

## 许可

MIT License
