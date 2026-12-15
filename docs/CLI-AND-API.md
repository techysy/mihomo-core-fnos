# 命令行 `mihomoctl` 与状态页 API

本文档包含 `mihomoctl` 全平台命令行工具（含 Agent 自动化规范）、状态页 HTTP API（`:9092`）以及可配置环境变量参考。

---

## 命令行与 Agent 调用（`mihomoctl`）

`mihomoctl` 仅依赖 Python 标准库，随全平台分发包内置提供，**不依赖状态页在线**：本地模式下直接调用 `status_server` / `core_manager` 同一套引擎（原子写盘、`mihomo -t` 校验、失败回滚），指定 `--remote` 时走状态页 HTTP API。专为个人终端运维与 **AI Agent / 自动化脚本调用**设计。

### 各平台调用方式

| 平台 | 命令入口 | 说明 |
| --- | --- | --- |
| PyPI / pipx | `mihomoctl …` 或 `mihomo-core ctl …` | 全局 PATH 直接可用 |
| Windows 桌面安装版 | `"%LOCALAPPDATA%\Programs\Mihomo Core\mihomoctl.exe"`（或 `MihomoCore.exe ctl …`） | 随安装器附带原生控制台 CLI |
| macOS 桌面 `.app` | `/Applications/MihomoCore.app/Contents/MacOS/mihomoctl` | 打包在 `.app` 内，可软链至 `/usr/local/bin/mihomoctl` |
| Homebrew | `mihomoctl …`（或 `mihomo-core`） | Formula 自动注册到 Homebrew `bin/` |
| Docker | `docker exec mihomo-core mihomoctl …` | 镜像内已链至 `/usr/local/bin/mihomoctl` |
| Linux Server / fnOS | `./mihomoctl …`（或 `/volN/@appcenter/mihomo-core/mihomoctl`） | 位于安装目录根路径 |
| 任意机器远程调度 | `mihomoctl --remote http://<HOST>:9092 --key <KEY> …` | 跨机控制 NAS / 容器 / 服务器 |

### Agent 自动化调用规范

- **结构化输出**：追加 `--json` 获取标准 JSON（如 `status --json`、`doctor --json`、`sub show --json`、`rules list --json`、`sysproxy status --json`）
- **非交互确认**：涉及重启 / 停止 / 热更新的操作传入 `--yes`（否则返回退出码 `4`，不阻塞交互提示）
- **确定性退出码**：`0` 成功 · `1` 执行失败 · `2` 参数或模式用法错误 · `3` 内核 / 状态页不可达 · `4` 需要 `--yes` 确认
- **鉴权与数据目录隔离**：通过 `--key`（或环境变量 `MIHOMO_STATUS_KEY`）传递 API 密钥，通过 `--data-dir` 指定隔离目录

```bash
# Agent 常用巡检与编排示例
mihomoctl doctor --json                             # 全链路体检（端口/配置/订阅/Geo/面板/权限）
mihomoctl status --json                             # 读取运行态、节点数、端口与平台信息
mihomoctl sub set "https://example.com/sub" "主订阅" --restart --json
mihomoctl rules add openai.com anthropic.com        # 幂等追加规则并自动热重载
mihomoctl sysproxy on --json                        # 桌面端开启系统代理
mihomoctl core update --yes                         # 非交互式内核热更新
mihomoctl --remote http://192.168.31.101:9092 --key "$KEY" status --json
```

### 全部子命令

| 命令 | 作用 |
| --- | --- |
| `status` | Clash API、内核 / 面板版本、模式、节点与规则数、订阅、平台、数据目录 |
| `doctor` | 体检：进程 / 端口 / 配置校验 / 关键设置 / 订阅 / 规则策略组 / geo 数据 / 面板 / 磁盘与权限 / 上游版本，每项带修复建议 |
| `config test` / `config show` | 用内核 `mihomo -t` 校验 `config.yaml` / 输出配置摘要 |
| `sub show` / `sub set <url> [名称]` / `sub clear` / `sub update` | 订阅查看、写入、清除与热重载拉取（支持 `--json`） |
| `rules list` / `add` / `del` / `set` / `file` | 自定义规则管理（裸域名自动补 `DOMAIN-SUFFIX,`）并自动热重载 |
| `sysproxy [status\|on\|off]` | 查询或切换桌面系统代理（Windows / macOS，支持 `--json`） |
| `core check` / `core update --yes` | 查询上游最新版 / 执行内核热更新 |
| `panel version` / `check` / `update --yes` / `prepare` | 内置 MetaCubeXD 面板查看、更新与预装 |
| `logs [行数] [--grep 正则]` | 日志尾部查询与过滤 |
| `start` / `stop` / `restart` / `status-svc` | 生命周期控制（依次兼容 `cmd/main`、`start.sh` 与 `/api/core/control`） |
| `api <路径> [方法] [JSON]` | 直通 Clash API，如 `api /proxies`、`api /configs PATCH '{"mode":"global"}'` |
| `version` | 版本、二进制路径、数据目录与架构信息 |

---

## 状态页 HTTP API（`:9092`）

状态页服务（`app/status_server.py`，仅用 Python 标准库）默认监听 `9092` 端口（桌面版绑定 `127.0.0.1`，服务端 / Docker / fnOS 绑定 `0.0.0.0`），除页面与 `/ui/`、`/_api/` 同源反代外提供以下 JSON 接口：

> 会改状态的动作推荐用 `POST`（早期 `GET` 入口仍保留兼容，响应会多带 `deprecated` 字段）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/` · `/setup` · `/init` | 状态页与订阅初始化 / 修改引导页 |
| `GET` | `/ui/*` · `/_api/*` | MetaCubeXD 静态资源与 Clash API 同源反向代理（含 WebSocket Upgrade 101 透传） |
| `GET` | `/api/status` | 内核在线、版本、模式、节点数、规则数、订阅状态、面板信息、`custom_rules`、`os`、`arch`、`install_channel`、`allow_lan`、`system_proxy_supported`、`data_dir`、端口、`tasks`、`auth` |
| `GET` | `/api/health` | 轻量健康检查：应用版本、内核版本、面板版本、架构、是否需要密钥 |
| `GET / POST` | `/api/subscription` | 查询当前订阅（开启密钥未鉴权时脱敏 `masked: true`）/ 保存或清除订阅（`action: set \| clear`） |
| `POST` | `/api/update_subscription` | 拉取订阅 → 适配端口与 `allow-lan` → 注入自定义规则 → `mihomo -t` 校验 → 原子写入 → 热重载；失败保留原配置 |
| `GET / POST` | `/api/system_proxy` | 查询或开关桌面系统代理（Windows / macOS） |
| `POST` | `/api/core/control` | 独立托管模式启停 / 重启内核（`action: start \| stop \| restart`） |
| `GET` | `/api/core_check` | 只查上游内核最新版：`{ok, current, latest, tag, arch, asset, url, size, uptodate}` |
| `POST` | `/api/update_core` | 内核热更新（**忽略请求体**，下载源只能由服务端查询）；已是最新返回 `{ok:true, uptodate:true}` |
| `GET` | `/api/panel_check` | 只查面板最新版：`{ok, current, latest, tag, asset, url, size, uptodate, installed, served}` |
| `POST` | `/api/update_panel` | 安装 / 更新内置面板：安全解压并整目录原子替换（直连失败走本地代理兜底）；任一步失败保留原面板 |
| `GET` | `/api/panel_version` | 内置面板状态：`{ok, version, served, path}` |
| `GET` | `/api/task_status?name=core\|subscription\|panel` | 任务分步进度（`state` / `step` / `detail` / `steps`），供页面模态框与 CLI 轮询 |
| `GET` | `/api/custom_rules` | 列出自定义规则 `{ok, rules[], count, path}` |
| `POST` | `/api/custom_rules` | `{"rule":"example.ai"}` 或 `{"action":"add\|remove\|set","rules":[…]}`：自动规范化类型、去重、原子写入并热重载 |
| `DELETE` | `/api/custom_rules?rule=example.ai` | 删除一条规则 |
| `POST` | `/api/config_test` | 用内核 `mihomo -t` 校验当前 `config.yaml` |
| `GET` | `/api/logs?tail=200` | 日志尾部（最多 2000 行 / 256KB） |

### 响应与鉴权约定

- **响应约定**：请求被受理就返回 HTTP `200`，业务成败看 JSON 里的 `ok`；只有忙（`409`）、未授权（`401`）、入参错误（`400`）、路径不存在（`404`）才返回非 `200`，方便 `curl -f` 与监控脚本区分。
- **可选鉴权**：设置环境变量 `MIHOMO_STATUS_KEY` 后，所有会改状态的接口需要 `X-Api-Key` 请求头（或 `?key=`，状态页会自动从地址读取并带上）；只读接口保持开放。未授权返回 `401`。

```bash
curl -s -X POST http://127.0.0.1:9092/api/custom_rules \
  -H "Content-Type: application/json" -d '{"rule":"example.ai"}'
# -> {"ok": true, "message": "规则已添加", "applied": ["DOMAIN-SUFFIX,example.ai"], "count": 3, "reloaded": true}

curl -s -X POST http://127.0.0.1:9092/api/update_subscription | jq
curl -s http://127.0.0.1:9092/api/task_status?name=subscription | jq '.state,.step,.detail'
```

---

## 环境变量参考

全部可选，按需设置：

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `MIHOMO_STATUS_PORT` | `9092` | 状态页端口 |
| `MIHOMO_PROXY_PORT` | `7890` | 混合代理端口（订阅改写按此值强制） |
| `MIHOMO_API_PORT` | `9090` | Clash API 端口 |
| `MIHOMO_CLASH_API` | `http://127.0.0.1:9090` | Clash API 完整地址 |
| `MIHOMO_BIND_HOST` | 桌面 `127.0.0.1` / 服务端 `0.0.0.0` | 状态页 HTTP 监听地址 |
| `MIHOMO_ALLOW_LAN` | 桌面 `0` / 服务端 `1` | 订阅改写时是否启用局域网访问 |
| `MIHOMO_MANAGE_CORE` | `0`（`--manage-core` 时为 `1`） | 启用独立内核托管模式 |
| `MIHOMO_DATA_DIR` | 按平台自动推导 | 覆盖数据目录路径 |
| `MIHOMO_CORE_BIN` | 自动探测 | 指定外部 `mihomo` 二进制路径 |
| `MIHOMO_PANEL_REPO` | `MetaCubeX/metacubexd` | 内置面板的上游仓库 |
| `MIHOMO_PANEL_ASSET` | `compressed-dist.tgz` | 面板 release 资产名 |
| `MIHOMO_PANEL_PROXY` | `http://127.0.0.1:<代理端口>` | 面板直连失败时的兜底代理 |
| `MIHOMO_PANEL_DIST` | 随包 `panel-dist` | 面板静态文件来源目录（打包 / 测试用） |
| `MIHOMO_STATUS_KEY` | 空（不鉴权） | 设置后写操作需带 `X-Api-Key` 或 `?key=` |
| `MIHOMO_SKIP_CONFIG_TEST` | 空 | 设为 `1` 跳过 `mihomo -t` 校验（仅排障逃生用） |
| `MIHOMO_CORE_ARCH` | 按 `platform.machine()` | 手工指定内核热更新的资产架构 |
| `MIHOMO_REPO` | `MetaCubeX/mihomo` | 热更新查询的上游仓库 |
| `MIHOMO_GITHUB_API` / `MIHOMO_GITHUB_BASE` | 官方地址 | 指向 GitHub 镜像 |
| `MIHOMO_CMD_TIMEOUT` / `MIHOMO_START_WAIT` | `8` / `40` | `cmd/main` 单次命令超时 / 就绪等待秒数 |
