# 每日全自动签到（Daily Auto Check-in）

一个跑在本机 Windows 上的全自动每日签到脚本，用 `pythonw.exe` 无窗口运行，覆盖三个桌面客户端的每日福利领取：

| 平台 | 签到方式 | 入口 |
|------|----------|------|
| 商汤小浣熊（SenseRaccoon） | CDP 点击「领取积分」+ 拖动滑块验证 | `D:\raccoon\raccoon-ai\商汤小浣熊.exe`（`--remote-debugging-port=9224`） |
| WorkBuddy | CDP 驱动点击「立即领取」 | `D:\workbuddy\WorkBuddy.exe`（环境变量 `NODE_ENV=development` + `WORKBUDDY_REMOTE_DEBUGGING_PORT=9222`） |
| TRAE CN | CDP 驱动点击「签到」 | `C:\Users\14976\AppData\Local\Programs\Trae CN\Trae CN.exe`（`--remote-debugging-port=9223`） |

## 目录结构

```
sign in/
├── checkin.py          # 主入口，三平台签到逻辑
├── cdp.mjs             # CDP 辅助（node 原生 WebSocket），供 WorkBuddy / TRAE / 小浣熊 使用
├── slide.mjs           # 阿里云滑块验证码拖动（CDP Input.dispatchMouseEvent），供小浣熊使用
├── install_task.ps1    # 注册/清理 Windows 计划任务（需管理员）
├── probe.py            # 调试探针工具（正常签到不依赖）
├── resolve_lnk.ps1     # 解析 .lnk 快捷方式路径（调试用）
├── uia_dump.ps1        # UI Automation 枚举窗口（调试用）
├── state.json          # 每日已签状态（运行期生成，按平台记录日期）
└── logs/
    └── checkin.log     # 运行日志
```

## 版本管理（Git）

仓库已初始化，远端为 `origin`（GitHub）。运行期生成的文件已由 `.gitignore` 排除，不会误提交：

- `state.json`（每日已签状态）
- `logs/`（运行日志）
- `__pycache__/`、`*.pyc`
- `.workbuddy/`（WorkBuddy 本地缓存）

日常更新：

```powershell
cd "D:\qiandao\sign in"
git add checkin.py README.md    # 或 git add -A
git commit -m "描述本次改动"
git push
```

## 环境要求

- Windows 10/11
- Python 3.12（[python.org 下载](https://www.python.org/downloads/)）
- Node.js（供 `cdp.mjs` 使用，用于 WorkBuddy / TRAE / 小浣熊 的 CDP 控制）
- 三个客户端已安装（路径见上表）

## 手动运行

```powershell
# 全部平台（无窗口）
pythonw.exe "D:\qiandao\sign in\checkin.py"

# 控制台观察日志
python "D:\qiandao\sign in\checkin.py"

# 只跑某个平台：raccoon / workbuddy / trae
python "D:\qiandao\sign in\checkin.py" --only workbuddy

# 忽略「今日已完成」强制重跑
python "D:\qiandao\sign in\checkin.py" --force
```

## 注册每日自动执行（计划任务）

用**管理员 PowerShell** 运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "D:\qiandao\sign in\install_task.ps1"
```

脚本会：

1. 清理旧版本的残留任务 `QiandaoDaemon` / `QiandaoCatchup`（若存在）；
2. 注册单一任务 **`QiandaoAutoCheckin`**，触发器为：**登录时 / 每日 10:05 / 睡眠唤醒后**；
3. 以 `pythonw.exe` 无窗口方式运行 `checkin.py`。

卸载：

```powershell
Unregister-ScheduledTask -TaskName "QiandaoAutoCheckin" -Confirm:$false
```

## 运行逻辑

- **启动前自检**：程序先判断「今天是否已完整签到成功」（读 `state.json` 的 `last_success` + 当日日志中 `本次完成：… 失败 0` 且三平台齐全的记录），若是则直接退出，不再重复运行。
- **可用网络校验**：不以「已连网」为凭，而是发起真实 HTTP(S) 请求并校验响应（微软连通性探测文本 / baidu / qq 返回 200），确认网络确实可用后才开始签到；否则轮询等待（最多 180 秒）。
- **状态记录**：`state.json` 按平台记录「最近一次成功签到」的日期（`YYYY-MM-DD`），每个平台动手前都会先确认当天是否已签，已签则直接跳过。
- **WorkBuddy**：除 `state.json` 外，还会扫描 `~/.workbuddy/logs/<日期>/*.log` 中的 `daily-checkin` 请求记录，避免「点击成功但按钮未消失」的误判。
- **失败即退出**：每个平台独立 try/finally，启动的客户端在结束后清理，不残留进程。

## 关键实现说明

- **TRAE 账号入口**：通过 CDP 查找 `BUTTON.accountTrigger-*`（底部账号按钮，类名带哈希后缀，用前缀匹配）打开账号菜单；再点击菜单内文本为「每日签到」的菜单项，弹出签到横幅；横幅主按钮文本「签到」（未签）/「已领取」（已签），点击后以翻转为「已领取」确认成功。
- **WorkBuddy 进程识别**：实际进程名为 `WorkBuddy-app.exe`（根目录 `WorkBuddy.exe` 只是 .NET 启动器）；若已运行但未开 CDP 端口，脚本会杀掉后重启（单实例会忽略二次启动的调试参数）。
- **WorkBuddy 调试端口（5.14.2 起）**：新版客户端启动时会剥离 `--remote-debugging-port` 等调试开关（启动日志可见 `[WorkBuddy] stripped N debug launch switch(es)`），命令行传参已无法开启 CDP，卡在「CDP 端口未就绪」。脚本改为在启动时设置环境变量 `NODE_ENV=development`（令 `isDevToolsEnabled()` 为真，不再剥离）和 `WORKBUDDY_REMOTE_DEBUGGING_PORT=9222`，由客户端自行开启 CDP 调试端口并放行本机来源。
- **小浣熊每日积分**：首页侧边栏「今日积分待领取」卡片上直接点「领取积分」，会弹出阿里云滑块验证码（提示「请按住滑块，拖动到最右边」），由 `slide.mjs` 通过 CDP `Input.dispatchMouseEvent` 模拟人类轨迹（先加速后减速 + 轻微纵向抖动）拖动通过；以出现「积分已到账」或按钮翻转为「每日积分已领取」（disabled）确认成功。首页无「领取积分」按钮时进积分中心确认，已领取则直接跳过。

## 常见问题

- **提示找不到 pythonw.exe / checkin.py**：检查 `install_task.ps1` 顶部的路径，或确认 Python 3.12 安装位置。
- **WorkBuddy 停在「CDP 端口未就绪」**：确认 `checkin.py` 为最新版——WorkBuddy 5.14.2+ 会剥离命令行 `--remote-debugging-port`，需通过 `NODE_ENV=development` + `WORKBUDDY_REMOTE_DEBUGGING_PORT=9222` 启动才能开启 CDP。
- **路径含空格**：项目目录名 `sign in` 含空格，`checkin.py` 全程用 `__file__` 相对定位，不受影响；计划任务参数已加引号处理。
