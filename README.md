# TK Leaderboard

一个本地的 TikTok 账号数据榜单面板：从 WPS 多维表格同步账号和负责人，按天采集公开主页数据，提供负责人汇总、账号明细、增长视图和分级权限。

## 功能

- 从 WPS 智能表格同步「新过中号」账号名单
- 按负责人统计每天发布的账号、视频、播放、爱心、评论、收藏、转发和粉丝
- 只统计 60 秒及以上的视频
- 60 天数据窗口，支持按日期查看当天明细
- 负责人页支持「汇总 / 增长」，3/7/15/30/60 天环比
- 四种角色：管理员、组长、负责人、公司大屏
- 非管理员新账号首次登录需修改初始密码；密码输入框支持显示/隐藏明文
- 管理员、组长和公司大屏可查看 WPS 变更日志：负责人调动、移出名单和状态变化
- 管理员、组长和公司大屏可查看月度账号漏斗报告：谷歌自注册 → 进入杭州 tk 已投流 →【新】过中号 / 其他状态细分
- 管理员、组长和负责人可查看「补粉提醒」：列出粉丝量低于 10,000 的【新】过中号（编号、id、粉丝量、负责人），按权限过滤负责人数据
- 负责人账号只能查看自己负责人的账号明细；组长可绑定多个负责人；公司大屏只看公司总量和负责人汇总
- SQLite 单文件存储，无需额外数据库
- 移动端和桌面端自适应

## 技术栈

- Python 3.10+ 标准库 HTTP 服务
- SQLite
- yt-dlp 读取 TikTok 公开主页
- 原生 HTML / CSS / JavaScript

## 目录

- `app/collector.py`：采集器
- `app/web.py`：HTTP 服务、权限和 API
- `app/sync_roster.py`：从 WPS 同步名单
- `app/sync_funnel.py`：生成月度账号漏斗报告
- `app/apply_roster.py`：把最新名单的负责人/状态写入数据库并重建每日汇总
- `app/router_control.py`：按手机编号读取 WPS 出口 IP 并控制 OpenClash 手动出口（默认关闭）
- `app/static/`：前端
- `data/`：运行数据（账号名单、SQLite、日志，均不入库）

## 本地运行

```bash
python3 app/collector.py --limit 2 --force
python3 app/web.py
```

打开 `http://127.0.0.1:8095`。

采集器需要安装 `yt-dlp`，并在 `app/config.json` 中配置 `ytdlp` 路径；如果所在网络无法直接访问 TikTok，需要配置可用的 SOCKS 代理。

## 账号和登录

账号保存在 SQLite 的 `users` 表，密码使用 PBKDF2 哈希。首次启动且没有任何用户时，会生成一个管理员账号，并把初始密码写入服务器本地的 `initial_admin_password.txt`（权限 600）。

浏览器登录后使用 30 天有效的 HttpOnly Cookie。

## 数据说明

- `data/accounts.json` 是运行时名单，不包含在本仓库中
- 历史日期显示的是当天发布视频的当前累计数据，不是当天当时的历史快照
- 采集只读取 TikTok 公开主页，不需要登录 TikTok

## License

MIT
