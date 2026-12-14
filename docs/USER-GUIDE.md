# Mihomo Core 使用说明

> 状态页 `http://<NAS-IP>:9092` · 代理端口 `7890` · Clash API `9090`

## 快速上手

1. **App Center 安装** mihomo-core，安装后自动启动（自启服务）
2. 打开状态页确认 Clash API 显示「在线」
3. 配置订阅（见下）或手动导入节点配置
4. 局域网设备代理地址填 `http://<NAS-IP>:7890`

## 订阅初始化与修改（全平台适用）

- **状态页初始化与后续修改**：首次无订阅访问 `http://<地址>:9092/`（或直接打开 `http://<地址>:9092/setup`）时，顶部自动弹出「首次使用 · 初始化订阅地址」引导表单；配置后随时可点击状态页「订阅」行或再访 `/setup` 修改、替换或清除。
- **桌面端快捷体验**：Windows / macOS 桌面托盘首次未配置订阅时会自动弹出 `/setup` 向导；桌面端默认监听 `127.0.0.1`（防防火墙弹窗），通过托盘一键开启「系统代理」或切换「允许局域网」。
- **飞牛 fnOS 入口：App Center → mihomo-core → 应用设置**（与状态页配置实时同步）

| 字段 | 说明 |
|---|---|
| 订阅名称 | 自定义名称（如 机场A），留空自动命名 |
| 订阅链接 | 机场订阅 URL（clash 格式） |

保存后应用会在后台拉取订阅并热重载内核（慢订阅源不会卡住保存）。修改订阅时原有的 `custom-rules.txt` 自定义规则自动保留。

> - 订阅以**完整配置模式**生效（节点 + 规则 + 分组全按订阅内容）
> - 每次更新订阅会自动适配当前平台网络策略（fnOS / Docker / Server 强制 `allow-lan: true`，桌面端跟随托盘设置）与端口 `7890 / 9090`
> - **新配置先用内核 `mihomo -t` 校验，通过才替换现有配置**；校验不通过时原配置保持不变，弹窗会说明原因
> - 首次配置后打开状态页会自动获取一次

## 状态页的弹窗（v1.1.6 起）

点击「内核版本」「面板版本」「订阅」后，全部在**页面内的对话框**里完成，不再弹出浏览器原生的系统确认框（fnOS 桌面里那种带「x.x.x.x:9092 上的嵌入式页面显示」标题的窗口）。

一次更新分三段：

1. **确认**：说明版本跨度、下载体积、会不会中断代理，可「取消」
2. **进度**：每一步实时打勾（检查 → 下载 → 解压校验 → 替换 → 重启），当前步骤带说明
3. **结果**：成功绿勾 / 失败红叉，失败时定位到具体步骤并注明「原配置 / 原内核未被改动，可直接重试」

键盘与鼠标：`Esc` 关闭确认框、`回车` 触发主按钮、点遮罩可关闭；**任务进行中不能关闭**（避免误判卡死后重复点击）。同一时刻只允许一个更新任务，重复点击会提示「已有更新任务在进行中」。

## 内核热更新（v1.1.2+）

状态页「内核版本」行显示当前版本（橙色可点击）。点击 → 确认后自动：

```
GitHub 查最新版 → 下载 → 解压校验 → 原子替换二进制 → 重启内核进程
```

- 全程约 10~60 秒（取决于网络），期间代理中断几秒
- **任何一步失败都不会动原内核**，重试即可
- 已是最新版本时会提示「已是最新」
- v1.1.6 起按本机架构选择上游安装包（x86 / ARM / riscv64 等）；上游没有适配包时会在下载前就明确拒绝
- 注意：App Center 升级 fpk 会把内核恢复为打包时版本，热更新适用于两次发版之间快速跟进上游

## 命令行 mihomoctl（v1.1.6 新增）

状态页打不开、订阅拉取失败、想批量加规则时，用随包附带的命令行工具。它和状态页是同一套逻辑，**不需要状态页在线**。

```bash
# 在 NAS 的 SSH 终端里（路径按你的存储卷调整）
cd /vol1/@appcenter/mihomo-core

./mihomoctl doctor          # 体检：一次看清哪里不对，每项带修复建议
./mihomoctl status          # 总览
./mihomoctl sub update      # 重新拉取订阅
./mihomoctl core check      # 只查上游最新版
./mihomoctl rules add openai.com
./mihomoctl logs 200 --grep "error|fatal"
./mihomoctl --help          # 全部命令
```

在别的电脑上也能操作 NAS（走状态页 API）：

```bash
mihomoctl --remote http://192.168.31.101:9092 status
mihomoctl --remote http://192.168.31.101:9092 doctor
```

常用参数：`--json`（脚本 / 监控用）、`--yes`（确认会中断代理的操作）、`--timeout 秒`、`--key`（设了 API 密钥时）。
退出码：`0` 成功 · `1` 失败 · `2` 用法错误 · `3` 连不上内核 / 状态页 · `4` 需要加 `--yes`。

## Agent / 自动化 CLI 调用独立单元

全平台分发产物（PyPI `mihomoctl` / `mihomo-core ctl`、Windows `Mihomo Core\mihomoctl.exe`、macOS `MihomoCore.app/Contents/MacOS/mihomoctl`、Docker `/usr/local/bin/mihomoctl`、Linux Server & fnOS `./mihomoctl`）均内置同一 CLI：

```bash
mihomoctl doctor --json
mihomoctl status --json
mihomoctl sub show --json
mihomoctl sub set "https://example.com/sub" "主订阅" --restart --json
mihomoctl rules add openai.com anthropic.com
mihomoctl sysproxy status --json
mihomoctl core update --yes
mihomoctl --remote http://<HOST>:9092 --key "<API_KEY>" status --json
```

## 状态页各项说明

| 项目 | 含义 | 操作 |
|---|---|---|
| Clash API (:9090) | 内核在线状态 | — |
| 内核版本 | 当前 mihomo 版本 | 点击 = 检查并更新 |
| 面板版本 | 内置 MetaCubeXD 面板版本 | 点击 = 检查并安装/更新（换文件不重启内核） |
| 模式 | rule/global/direct | 面板切换 |
| 节点数 | 加载的节点总数 | — |
| 规则数 | 分流规则数 | — |
| 订阅 | 订阅状态与节点数 | 点击 = 手动获取 |
| 混合代理端口 | 固定 7890 | — |

页面底部是高亮文字「MetaCubeXD」（点击进入面板）。

## 内置 MetaCubeXD 面板

面板由内核自带（`external-ui`）托管，与 Clash API 同一个端口、同一个源：

1. **桌面图标直接进面板**（v1.2.3 起，v1.2.6 起同源反代兼容外网 HTTPS）：图标指向 `:9092/ui/`，内核已挂载面板时由状态页同源反代 `/ui/` 与 `/_api/`（局域网与外网 FN Connect / HTTPS 均可直接连接）；还没挂载时回落状态页并提示「点面板版本安装」，不会白屏。局域网浏览器也可直接访问 `http://<NAS-IP>:9090/ui/`
2. 无需填写 API 地址 —— 打开即连
3. 切换节点 / 测延迟 / 看连接均在面板操作
4. **面板右下角「← 状态页」浮钮**回到状态页（`http://<NAS-IP>:9092`）：内核 / 面板热更新、订阅拉取、自定义规则都在状态页做。浏览器里访问 `:9092` 仍是状态页，底部高亮文字「MetaCubeXD」进面板
4. 面板右下角有「← 主页」浮钮，点它返回状态页（fnOS 桌面窗口里跳过来也能回去，不需要独立的面板应用）
4. 面板文件随安装包分发；点「面板版本」可检查并更新到上游最新版（下载 `compressed-dist.tgz`，校验通过才替换，原面板始终可回退）

> 首次挂上面板需要重启一次内核（`external-ui` 路由只在内核启动时注册，热重载不会补上）；之后更新面板只换静态文件，不重启、代理不中断。

## 常见问题

| 现象 | 处理 |
|---|---|
| 更新订阅后局域网设备断网 | v1.1.2 起已自动强制 allow-lan: true；旧版本请手动检查 config.yaml |
| 状态页打不开 | 先 `mihomoctl doctor`；App Center 重启应用；确认 9092 端口未被占用 |
| 内核更新提示"下载失败" | GitHub 直连偶发中断，直接重试一次；原内核不受影响 |
| 更新后内核还是旧版 | fpk 升级会还原打包时内核，重新点击热更新即可 |
| 订阅获取失败 | `mihomoctl sub update` 看具体原因；链接有效性、是否返回 HTML（需登录）、是否为 Clash YAML |
| 提示「新配置校验未通过」 | 订阅内容有问题（缺策略组、节点字段不合法）；原配置未改动，可换订阅或调整规则 |
| 提示「已有更新任务在进行中」 | 上一次更新还没结束，等它完成；卡住超过 10 分钟会自动回收 |
| 端口被占用 / 残留进程 | `mihomoctl doctor` 指出占用者；**不要** `pkill -f mihomo`（会杀别的 Clash 实例），用 `lsof -i :9090` 精确定位 |

## 数据目录

按平台自动隔离数据目录（卸载或容器重建不丢失用户配置与自定义规则）：

- Windows 桌面：`%APPDATA%\mihomo-core\`
- macOS / Linux / PyPI / Homebrew：`~/.mihomo-core/`
- Docker：`/data`
- 飞牛 fnOS：`/volN/@appdata/mihomo-core/`

```
<DATA_DIR>/
├── config.yaml          # 运行配置（订阅更新会重写；失败时保留上一份）
├── config.yaml.prev     # 热重载失败时用于回滚的上一份（正常情况会被清掉）
├── subscription_url     # 订阅配置（名称|链接）
├── custom-rules.txt     # 自定义规则（订阅更新不覆盖）
├── desktop.json         # 桌面端托盘偏好设置
├── geoip.metadb         # IP 库
├── cache.db             # 内核缓存
├── mihomo.log           # 运行日志（内核、状态页、生命周期脚本）
├── mihomo.pid · status.pid
└── lifecycle.lock[.d]   # 生命周期互斥锁（异常残留会自动回收）
```

卸载应用不会删除数据目录；完全清除需手动删除该目录。
