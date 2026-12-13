<div align="center">

# Mihomo Core（mihomo-core-fnos）

**把 mihomo（Clash Meta）内核装进飞牛 fnOS：开机自启的局域网代理，应用设置里填订阅即可用，状态页一键热更新内核**

[![Release](https://img.shields.io/github/v/release/techysy/mihomo-core-fnos?label=%E7%89%88%E6%9C%AC&color=2563eb)](https://github.com/techysy/mihomo-core-fnos/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/techysy/mihomo-core-fnos/total?label=%E4%B8%8B%E8%BD%BD&color=16a34a)](https://github.com/techysy/mihomo-core-fnos/releases)
[![Platform](https://img.shields.io/badge/%E5%B9%B3%E5%8F%B0-%E9%A3%9E%E7%89%9B%20fnOS%EF%BC%88x86%20%7C%20ARM%EF%BC%89-6b7280)](#下载)
[![Python](https://img.shields.io/badge/Python-%E2%89%A5%203.7-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/%E8%AE%B8%E5%8F%AF-MIT%20%2B%20GPLv3%EF%BC%88%E5%86%85%E6%A0%B8%EF%BC%89-f59e0b)](LICENSE)

[下载](#下载) · [功能](#功能) · [快速开始](#快速开始) · [配置与订阅](#配置与订阅) · [命令行 mihomoctl](#命令行-mihomoctl) · [状态页 API](#状态页-api) · [更新日志](CHANGELOG.md) · [使用说明](docs/USER-GUIDE.md)

<img src="https://github.com/user-attachments/assets/c46ff9d2-d7df-4b34-a07f-e85866b48aaa" width="860" alt="Mihomo Core 状态页（内置 MetaCubeXD 面板入口）">

</div>

独立的 mihomo 内核代理服务，作为 fnOS 应用随系统自启；**MetaCubeXD 面板已内置**，由内核直接托管在 `http://<NAS-IP>:9090/ui/`，与 API 同源、打开即连，不需要再单独安装面板应用。

| 端口 | 用途 |
| --- | --- |
| `7890` | 混合代理（HTTP / SOCKS5），局域网设备的代理出口 |
| `9090` | Clash API（控制端）+ 内置 MetaCubeXD 面板（`/ui/`） |
| `9092` | 自带状态页（fnOS 桌面入口）+ 局域网 API |

## 下载

从 [**Releases**](https://github.com/techysy/mihomo-core-fnos/releases/latest) 下载与 NAS 架构对应的 fpk：

| 平台 | 文件 | 说明 |
| --- | --- | --- |
| 飞牛 fnOS x86（Intel / AMD） | `mihomo-core-<版本>-x86.fpk` | url 版：桌面图标在系统浏览器打开面板 |
| 飞牛 fnOS x86（Intel / AMD） | `mihomo-core-<版本>-iframe-x86.fpk` | iframe 版：状态页嵌在 fnOS 桌面窗口里 |
| 飞牛 fnOS ARM（aarch64） | `mihomo-core-<版本>-arm.fpk` | url 版 |
| 飞牛 fnOS ARM（aarch64） | `mihomo-core-<版本>-iframe-arm.fpk` | iframe 版 |

> url 版与 iframe 版功能完全相同，只是桌面入口的打开方式不同，二选一安装即可。
> 安装包内的 mihomo 内核、`geoip.metadb`、`geosite.dat` 均为构建时 MetaCubeX 上游的最新版。v1.1.2 及更早版本只有 x86 包，文件名为 `mihomo-core-<版本>.fpk` / `mihomo-core-<版本>-iframe.fpk`。
> 原标注适用于 fnOS 1.1.31xx 及以上；`manifest` 未声明最低系统版本，应用中心不会据此拦截安装。

## 架构

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture.svg">
  <img src="docs/architecture-light.svg" width="860" alt="Mihomo Core 架构">
</picture>

</div>

- **mihomo-core**（本应用）：运行 mihomo 内核，提供代理（7890）、控制 API 与内置面板（9090，面板在 `/ui/`），附带状态页（9092）
- **MetaCubeXD 面板**（内置）：随包分发的官方静态文件，由内核 `external-ui` 托管，切换节点 / 测延迟 / 看连接，无需另装应用

## 功能

**内核服务**
- **开机自启**：mihomo 内核作为 fnOS 应用服务运行，`cmd/main` 负责启动、停止、状态、重启、体检；启动后轮询确认 API 就绪（超时默认 40 秒，可用 `MIHOMO_START_WAIT` 调整），并能识别「进程起来就退出」的情况
- **启动串行化**：生命周期操作加文件锁（`flock`，无 flock 时用 `mkdir` 原子锁并自动回收脏锁），应用中心并发调用不会重复拉起内核
- **规则数据预置**：安装包自带 `geoip.metadb` 与 `geosite.dat`，启动时复制到数据目录，避免内核首次启动从公网下载失败
- **进程与端口清理**：停止 / 升级 / 卸载时只结束**本应用目录**的进程并释放 7890 / 9090 / 9092 —— 不再 `pkill -f mihomo`，同机跑着其他 mihomo / Clash 实例也不会被误杀；启动时若 9090 确由 mihomo 应答才视为已运行

**订阅**
- **应用设置填订阅**：在应用中心「应用设置」填订阅名称和链接，每次启动时以 `clash.meta` UA 拉取完整 YAML 写入 `config.yaml`（完整配置模式：节点、分组、规则全按订阅内容）；保存后立刻在后台拉取生效，慢订阅源不会卡住保存动作
- **防止订阅断开局域网**：拉取后强制 `mixed-port` / `port` / `socks-port` 为 `7890`、`external-controller` 为 `0.0.0.0:9090`、`allow-lan: true` —— **订阅里缺这几行也会补上**（v1.1.6 前只改写已存在的行）
- **写坏配置不可能**：新配置先落 `config.yaml.new`，用内核 `mihomo -t` **校验通过才替换正式配置**；原子写盘（fsync + rename），热重载失败自动回滚旧配置，中途断电/断网不会留下半份配置
- **内容判定**：订阅返回 HTML（需登录 / 被拦截）、JSON、Base64 节点列表或空响应时，直接给出原因并中止，不会把垃圾写进配置
- **手动获取 + 热重载**：状态页点击「订阅」行即可重新拉取，通过 Clash API `PUT /configs?force=true` 热重载，不重启进程；已配置订阅但还没有节点时，打开状态页会自动获取一次

**自定义规则**（v1.1.4+）
- **订阅更新不覆盖**：自定义规则单独保存在数据目录的 `custom-rules.txt`，每次拉取订阅后以 `type: file` 的 rule-provider 重新注入，并在 `MATCH` 兜底规则之前插入 `RULE-SET,custom,💬 Ai平台`；注入**幂等**（v1.1.6 前重复刷新可能叠加多条）
- **局域网 API 添加**：`POST /api/custom_rules` 追加规则并自动热重载，支持批量与删除（见 [状态页 API](#状态页-api)）

**状态页**（`http://<NAS-IP>:9092`，维护与更新入口）
- **运行状态**：Clash API 在线 / 离线、内核版本、面板版本、模式、节点数、规则数、订阅状态，每 5 秒刷新
- **页面内自定义对话框**（v1.1.6+）：点击「内核版本」「面板版本」「订阅」后，确认、分步进度、结果都在页面内的模态框里完成，样式与页面一致；**不再出现浏览器原生弹窗**（fnOS 桌面里那种带「x.x.x.x:9092 上的嵌入式页面显示」标题的系统框）。支持 Esc 取消 / 回车确认 / 点遮罩关闭，任务进行中不可误关；失败时定位到具体步骤并说明「原配置 / 原内核未被改动」
- **内核热更新**（v1.1.2+）：点击「内核版本」→ 查询 GitHub 最新版 → 下载 → 解压校验 → 原子替换二进制 → 重启内核进程，无需重新发版；任一步失败都保留原内核
- **多架构热更新**（v1.1.6+）：按本机 `platform.machine()` 选择上游资产（x86_64→amd64、aarch64→arm64、armv7l→armv7/armv6、riscv64、loongarch64 等），上游没有适配包时在下载前就明确拒绝；可用 `MIHOMO_CORE_ARCH` 手工指定
- **内置面板与一键更新**：面板静态文件随包分发（`app/panel-dist` → 数据目录 `ui/`），点「面板版本」即检查并更新（下载上游 `compressed-dist.tgz`，安全解压后整目录原子替换，不重启内核、代理不中断）；直连失败自动走本机 7890 兜底
- **统一入口**：桌面图标**直接打开 MetaCubeXD 面板**（`app/ui/config` 的 url 指向 `:9092/ui/`，由状态页同源反代 `/ui/` 与 `/_api/` 到内核，局域网与外网 HTTPS / FN Connect 均可直接使用；面板还没挂载时回落状态页并给一键安装提示，不会白屏）。面板「← 状态页」浮钮返回维护页，因此**不需要独立的面板 fpk**；浏览器访问 `:9092` 仍是状态页，底部高亮文字「**MetaCubeXD**」在当前窗口同源直达面板（v1.2.4 起不再新开窗口）

**命令行 `mihomoctl`**（v1.1.6+，随包附带）
- **不依赖状态页在线**：在 NAS 上直接 import 状态页同一套引擎，也可 `--remote http://<NAS>:9092` 从其他机器操作
- **体检**：`mihomoctl doctor` 一次列清内核 API / 端口 / 配置校验 / 订阅 / 规则依赖的策略组 / geo 数据 / 面板 / 磁盘 / 权限 / 上游版本，每项带修复建议
- **覆盖日常操作**：状态、订阅读写与拉取、内核与面板更新、自定义规则增删、配置校验、日志过滤、生命周期控制、Clash API 直通
- 详见 [命令行 mihomoctl](#命令行-mihomoctl)

**合规**
- 随包附带 mihomo 的 GPLv3 许可证全文，安装时显示协议并需同意

## 快速开始

### 飞牛 fnOS

1. 从 [Releases](https://github.com/techysy/mihomo-core-fnos/releases/latest) 下载与架构对应的 fpk，在 fnOS 应用中心**手动安装**（安装时需同意许可协议）
2. 应用中心 → Mihomo Core →「**应用设置**」，填写订阅名称（可留空）与订阅链接并保存；然后重启应用，或打开状态页点击「订阅」行立即拉取
3. 打开桌面 **Mihomo Core** 图标 —— 直接进 MetaCubeXD 面板（`http://<NAS-IP>:9090/ui/`，与 API 同源，打开即连，无需填写地址）；面板右下角「**← 状态页**」浮钮回到状态页，确认「Clash API (:9090)」显示「在线」、节点数正常
   （订阅配置里带 `secret` 时，面板会提示一并填写。fnOS 每个应用只能注册一个桌面图标，v1.2.3 起这个图标给面板，状态页由面板里的浮钮进；浏览器直接访问 `http://<NAS-IP>:9092` 也能到状态页）
4. 局域网设备（手机 / 电脑）把 HTTP 或 SOCKS5 代理指向 `<NAS-IP>:7890`

> API 地址和代理地址请用 **NAS 的局域网 IP**（如 `192.168.31.101`），不要用 `127.0.0.1`（那是访问者自己的设备）。
> v1.1.4 安装包未附带默认 `config.yaml`：不配置订阅时，内核只会生成仅含 `mixed-port: 7890` 的最小配置，9090 不会开放、局域网也无法使用代理，状态页显示「离线」。请先完成第 2 步。

<details>
<summary><b>端口被占用 / 残留进程处理</b></summary>

卸载 / 重装后提示端口被占用（9090 / 7890 / 9092），说明有残留进程。SSH 到 NAS 执行：

**先试应用自己的清理逻辑**（v1.1.6 起只清本应用进程，最安全）：

```bash
/vol*/@appcenter/mihomo-core/cmd/main stop     # 或 mihomoctl doctor 看是谁占着端口
```

仍被占用时，**用 lsof 精确定位，不要用 `pkill -f mihomo`** —— 那会连带结束 NAS 上其他 mihomo / Clash 实例（别的应用、Docker 里的都可能中招）：

```bash
# 看端口被谁占用
lsof -i :9090 -i :7890 -i :9092
# 确认命令行确实是本应用（路径含 @appcenter/mihomo-core）再杀
ps -p <PID> -o args=
kill -9 <PID>

# 确认端口已释放（应无输出）
ss -tln | grep -E ':9090|:7890|:9092'
```

卸载时应用已自动清理进程和端口；仍被占用多半是手动测试的残留，或端口被别的应用占用（`mihomoctl doctor` 会指出是哪一种）。

</details>

## 配置与订阅

**订阅（应用设置）**

| 字段 | 说明 |
| --- | --- |
| 订阅名称 | 自定义名称（如「机场A」），显示在状态页「订阅」行；可留空 |
| 订阅链接 | 返回 **Clash / mihomo YAML** 的订阅地址；留空保存即清除订阅 |

- 保存后写入数据目录的 `subscription_url`（格式 `名称|链接`）
- 配置了订阅时，**每次启动都会重新拉取并整份覆盖 `config.yaml`**：手工修改 `config.yaml` 会在下次启动时丢失，需要长期保留的规则请写进 `custom-rules.txt`
- 订阅内容原样写入配置，仅做上面的端口 / `allow-lan` 改写；Base64 节点列表等非 YAML 格式不会被转换

**端口**：7890 / 9090 / 9092 实际上是固定的——订阅拉取会强制改回 7890 / 9090，`cmd/main` 与状态页也按 9090 检测内核是否在线，改动 `config.yaml` 里的端口会导致状态检测失败。

**自定义规则**：`<数据目录>/custom-rules.txt`，每行一条 mihomo classical 规则，例如：

```
DOMAIN-SUFFIX,ai
DOMAIN-SUFFIX,example.com
```

规则统一走名为 `💬 Ai平台` 的策略组，**订阅里必须存在同名 proxy-group**，否则配置加载失败。仓库根目录的 `custom-rules.txt` 只是示例，不会打进安装包。

**数据目录**（`TRIM_PKGVAR`，一般为 `/volN/@appdata/mihomo-core/`）

```
/volN/@appdata/mihomo-core/
├── config.yaml          运行配置（配置订阅后每次启动 / 手动获取都会重写）
├── subscription_url     订阅配置（名称|链接）
├── custom-rules.txt     自定义规则（订阅更新不覆盖）
├── geoip.metadb         IP 库（每次启动从安装包覆盖）
├── geosite.dat          站点库（不存在时从安装包复制）
├── ui/                  内置 MetaCubeXD 面板静态文件（内核 external-ui 指向这里）
├── ui.version           已装面板版本（放在 ui 外：内核按「目录为空」决定是否自动下载）
├── cache.db             内核缓存
├── mihomo.log           内核、状态页与生命周期脚本日志
└── mihomo.pid · status.pid
```

卸载应用不会删除数据目录；完全清除需手动删除该目录。更多说明与常见问题见 [使用说明](docs/USER-GUIDE.md)。

## 命令行 mihomoctl

`app/mihomoctl`（随安装包附带，仅用 Python 标准库）在 NAS 终端上管理内核、订阅、规则与更新。它**不需要状态页在线**：直接复用 `status_server.py` 里的同一套逻辑（原子写盘、`mihomo -t` 校验、失败回滚），因此不会出现「状态页挂了就没法修」的情况。

```bash
# 在 NAS 上（fnOS 的 SSH 终端），进入应用目录后：
/path/to/@appcenter/mihomo-core/mihomoctl status        # 总览
/path/to/@appcenter/mihomo-core/mihomoctl doctor        # 体检：一次看清哪里不对
```

> 用 `sudo -u mihomo-core` 或以应用用户执行，避免写不进数据目录。应用目录可从 `ls /vol*/@appcenter/` 找到；`cmd/main doctor` 也会转调它。

| 命令 | 作用 |
| --- | --- |
| `status` | Clash API、内核 / 面板版本、模式、节点与规则数、订阅、平台、数据目录 |
| `doctor` | 体检：进程 / 端口 / 配置校验 / 关键设置 / 订阅 / 规则策略组 / geo 数据 / 面板 / 磁盘与权限 / 残留临时文件 / 上游版本，每项带修复建议 |
| `config test` | 用内核 `mihomo -t` 校验当前 `config.yaml` |
| `config show` | 配置摘要（端口、`allow-lan`、节点 / 分组 / 规则 / provider 数量） |
| `sub show` | 查看已配置的订阅名称与链接 |
| `sub set <url> [名称]` | 写入订阅（校验 http/https，清洗空白）；`--restart` 立即拉取生效 |
| `sub clear` | 清除订阅 |
| `sub update` | 重新拉取订阅（校验通过才覆盖配置） |
| `rules list` | 列出自定义规则 |
| `rules add <规则>…` | 追加规则（裸域名自动补 `DOMAIN-SUFFIX,`），去重后热重载 |
| `rules del <规则>…` | 删除规则 |
| `rules set <规则>…` | 用给定列表覆盖全部规则 |
| `rules file <路径\|->` | 从文件或 stdin 批量覆盖 |
| `core check` | 只查上游最新版（含资产名与体积），不下载 |
| `core update --yes` | 内核热更新（需 `--yes` 确认，会重启内核） |
| `panel version` / `panel check` / `panel update --yes` | 内置面板状态 / 查上游最新版 / 安装或更新（需 `--yes`） |
| `panel prepare` | 装配内置面板：装入随包静态文件 + 给 config.yaml 补 `external-ui`（`cmd/main` 启动前调用） |
| `logs [行数] [--grep 正则]` | 日志尾部，可按正则过滤 |
| `start` / `stop` / `restart` / `status-svc` | 转调 `cmd/main` 生命周期（`stop` / `restart` 需 `--yes`） |
| `api <路径> [方法] [JSON]` | 直通 Clash API，如 `api /proxies`、`api /configs PUT '{"path":"…"}'` |
| `version` | 版本、路径、模式与配置 |

**常用选项**：`--json` 机器可读输出（适合监控采集）、`--quiet` 精简、`--yes` 确认有中断风险的操作、`--timeout 秒`、`--remote http://<NAS>:9092` 走状态页 HTTP（在别的机器上操作 NAS）、`--key` API 密钥、`--data-dir` 覆盖数据目录、`--port` 状态页端口。

**退出码**：`0` 成功 · `1` 失败 · `2` 用法错误 · `3` 连不上内核 / 状态页 · `4` 需要加 `--yes`。

```bash
mihomoctl doctor --json | jq '.findings[] | select(.level=="err")'
mihomoctl --remote http://192.168.31.101:9092 status
mihomoctl sub set "https://example.com/sub?token=xxx" "机场A" --restart
mihomoctl rules add openai.com anthropic.com "IP-CIDR,1.2.3.0/24,DIRECT"
mihomoctl core update --yes
mihomoctl logs 300 --grep "error|fatal"
```

## 状态页 API

状态页服务（`app/status_server.py`，仅用 Python 标准库）监听 `0.0.0.0:9092`，除页面本身外提供以下接口，均返回 JSON。

**会改状态的动作推荐用 POST**（v1.1.5 及更早文档里是 GET，GET 入口仍可用，只是响应多带一个 `deprecated` 字段）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | 内核在线、版本、模式、节点数、规则数、订阅状态、`panel_version` / `panel_installed` / `panel_served` / `panel_path`、`custom_rules`、`arch`、`data_dir`、端口、`tasks`（各任务进度）、`auth` |
| GET | `/api/health` | 轻量健康检查：应用版本、内核版本、面板版本、架构、是否需要密钥 |
| POST | `/api/update_subscription` | 拉取订阅 → 强制端口与 `allow-lan` → 注入自定义规则 → `mihomo -t` 校验 → 原子写入 → 热重载；失败保留原配置 |
| GET | `/api/core_check` | 只查上游最新版：`{ok, current, latest, tag, arch, asset, url, size, uptodate}` |
| POST | `/api/update_core` | 内核热更新（**忽略请求体**，下载源只能由服务端查询）；已是最新返回 `{ok:true, uptodate:true}` |
| POST | `/api/update_panel` | 安装 / 更新内置面板：查上游 → 下载 `compressed-dist.tgz`（直连失败走 7890 兜底）→ 安全解压（拒绝越界路径）→ 整目录原子替换 → 确保 `external-ui` 已配 → 必要时重启内核挂载 `/ui`；任一步失败保留原面板 |
| GET | `/api/panel_check` | 只查面板最新版：`{ok, current, latest, tag, asset, url, size, uptodate, installed, served}` |
| GET | `/api/task_status?name=core\|subscription\|panel` | 任务分步进度（`state` / `step` / `detail` / `steps`），供页面模态框轮询 |
| GET | `/api/custom_rules` | 列出自定义规则 `{ok, rules[], count, path}` |
| POST | `/api/custom_rules` | `{"rule":"example.ai"}` 或 `{"action":"add\|remove\|set","rules":[…]}`：自动规范化类型、去重、原子写入并热重载 |
| DELETE | `/api/custom_rules?rule=example.ai` | 删除一条规则 |
| GET | `/api/panel_version` | 内置面板状态：`{ok, version, served, path}`；未安装时 `ok:false` 并说明 |
| POST | `/api/config_test` | 用内核校验当前 `config.yaml` |
| GET | `/api/logs?tail=200` | 日志尾部（最多 2000 行 / 256KB） |

**响应约定**：请求被受理就返回 200，业务成败看 JSON 里的 `ok`；只有忙（409）、未授权（401）、入参错误（400）、路径不存在（404）才用非 200，方便 `curl -f` 与监控脚本区分。

**可选鉴权**：设置环境变量 `MIHOMO_STATUS_KEY` 后，所有会改状态的接口需要 `X-Api-Key` 请求头（或 `?key=`，状态页会自动从地址读取并带上）；只读接口保持开放。未授权返回 401，页面也会提示在地址后加 `?key=你的密钥`。

```bash
curl -s -X POST http://<NAS-IP>:9092/api/custom_rules \
  -H "Content-Type: application/json" -d '{"rule":"example.ai"}'
# → {"ok": true, "message": "规则已添加", "applied": ["DOMAIN-SUFFIX,example.ai"], "count": 3, "reloaded": true}

curl -s -X POST http://<NAS-IP>:9092/api/update_subscription | jq
# → {"ok": true, "message": "机场A：订阅更新成功（128 个节点）", "nodes": 128, "reloaded": true}

curl -s http://<NAS-IP>:9092/api/task_status?name=subscription | jq '.state,.step,.detail'
```

## 项目结构

```
mihomo-core-fnos/
├── app/                          打包进 app.tgz 的应用文件
│   ├── status_server.py          状态页 + 局域网 API（:9092）；也是 mihomoctl 的引擎
│   ├── mihomoctl                 命令行工具（状态 / 体检 / 订阅读写 / 更新 / 规则 / 校验 / 日志）
│   ├── ui/config                 fnOS 桌面入口（iframe / url，指向 9092）
│   └── GPL-3.0.txt               mihomo 许可证全文
│                                 （mihomo、geoip.metadb、geosite.dat 不入库，构建时下载）
├── cmd/
│   ├── main                      start / stop / status / restart / reload / doctor / cli
│   ├── config_callback           应用设置保存 → 校验并写 subscription_url → 后台拉取生效
│   ├── upgrade_init              升级前停止（复用 cmd/main stop，只清本应用进程）
│   ├── uninstall_callback        卸载清理（按 PID 文件 + 本应用路径精确清理，保留数据目录）
│   └── install_* · config_init · uninstall_init · upgrade_callback   其余钩子
├── config/                       privilege（以 package 用户运行）· resource（数据共享目录）
├── wizard/config                 应用设置表单（订阅名称 / 订阅链接）
├── manifest                      fpk 清单（版本、架构、服务端口 9092）
├── scripts/gen_icon.py           生成 fnpack 必需的 ICON.PNG / ICON_256.PNG
├── custom-rules.txt              自定义规则示例（不打包）
├── .gitattributes                强制 cmd / app / manifest 为 LF（CRLF 会让 NAS 报 bad interpreter）
├── docs/                         使用说明、测试报告、可行性报告、发布流程、论坛帖
├── .github/workflows/build-fpk.yml   在线打包（tag 触发，x86 / ARM × url / iframe）
├── CHANGELOG.md · LICENSE
└── README.en.md                  英文说明（未随本次改动同步）
```

<details>
<summary><b>开发者：源码构建与发版</b></summary>

**在线构建（推荐）**

推送 `v*` tag（或在 Actions 页手动运行并填写版本号）会触发 `build-fpk.yml`：

1. 版本号优先取 tag（`v1.1.4` → `1.1.4`），其次手动输入，最后读 `manifest`
2. x86（`ubuntu-24.04`）与 ARM（`ubuntu-24.04-arm`）两路并行：下载 MetaCubeX/mihomo 最新 `mihomo-linux-amd64|arm64-<tag>.gz`、MetaCubeX/meta-rules-dat 最新 `geoip.metadb` / `geosite.dat`、fnpack 1.2.1（校验 SHA256）
3. 用 sed 写入 `manifest` 的 `version` / `arch`（`x86_64` / `aarch64`）/ `platform`（`x86` / `arm`），运行 `scripts/gen_icon.py` 生成图标
4. 分别把 `app/ui/config` 的入口类型改为 `url` 和 `iframe` 各打一次包，产物 `mihomo-core-<版本>-<arch>.fpk` / `mihomo-core-<版本>-iframe-<arch>.fpk`
5. tag 构建时自动上传到对应 Release

**本地构建**

`.gitignore` 排除了大文件，clone 后需自行准备：

| 文件 | 说明 | 来源 |
| --- | --- | --- |
| `app/mihomo` | mihomo 内核二进制（x86 用 `linux-amd64`，ARM 用 `linux-arm64`） | [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo) Releases |
| `app/geoip.metadb` · `app/geosite.dat` | GeoIP / GeoSite 数据 | [MetaCubeX/meta-rules-dat](https://github.com/MetaCubeX/meta-rules-dat) Releases |
| `ICON.PNG` · `ICON_256.PNG` | fnpack 必需的图标 | `python3 scripts/gen_icon.py .` |
| `app/config.yaml`（可选） | 首次启动的默认配置，未配置订阅时使用 | 自行编写（v1.1.2 及以前的安装包曾附带，含 `external-controller: 0.0.0.0:9090`、`allow-lan: true`） |

```bash
python3 scripts/gen_icon.py .
# ARM 构建先把 manifest 改为 arch = aarch64、platform = arm
chmod +x cmd/* app/mihomoctl app/status_server.py   # fnpack 原样保留权限位
fnpack build -d .       # 输出 mihomo-core.fpk
```

**自测（提交前跑这个）**

```bash
python3 scripts/selftest.py            # 全部三套
python3 scripts/selftest.py --only engine -v
```

离线运行、不联网、不需要 NAS：用假 GitHub / 假内核 / 假订阅源 / 假 Clash API（含 `/ui` 挂载状态）与自造的面板压缩包，覆盖订阅改写与校验闸门、原子写盘与回滚、规则注入幂等、内核热更新各失败分支、**内置面板全链路**（external-ui 注入与幂等、下载→解压→原子替换、越界包拒绝、单顶层目录布局、体积上限、直连失败走代理兜底、随包面板装配、版本回读）、任务互斥、接口状态码与鉴权、页面不含原生弹窗、桌面入口 `/ui/` 的重定向与回落、CLI 本地与远程模式及退出码。`.github/workflows/tests.yml` 在 x86 与 ARM 两个 runner 上跑同一套检查。

**版本号**

版本号出现在三处：`manifest`（`version`）、`app/status_server.py`（`MIHOMO_APP_VERSION` 默认值）、`cmd/main`（`MIHOMO_APP_VERSION:-` 默认值）。在线构建只改 `manifest`，状态页显示的版本来自后两处，发版前需手动同步。早期在 NAS 上手工打包的流程与部署注意事项见 [docs/RELEASE.md](docs/RELEASE.md)。

**换行符**：`cmd/*` 与 `app/*.py`、`manifest` 必须是 **LF**（`.gitattributes` 已锁定）。Windows 上 `core.autocrlf=true` 检出带 CRLF 会让 NAS 报 `/bin/bash^M: bad interpreter`。

**环境变量**（全部可选，`cmd/main` 会自动传给状态页）

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `MIHOMO_STATUS_PORT` | `9092` | 状态页端口 |
| `MIHOMO_PROXY_PORT` | `7890` | 混合代理端口（订阅改写按此值强制） |
| `MIHOMO_API_PORT` | `9090` | Clash API 端口 |
| `MIHOMO_CLASH_API` | `http://127.0.0.1:9090` | Clash API 完整地址 |
| `MIHOMO_PANEL_REPO` | `MetaCubeX/metacubexd` | 内置面板的上游仓库 |
| `MIHOMO_PANEL_ASSET` | `compressed-dist.tgz` | 面板 release 资产名 |
| `MIHOMO_PANEL_PROXY` | `http://127.0.0.1:<代理端口>` | 面板直连失败时的兜底代理 |
| `MIHOMO_PANEL_DIST` | 随包 `panel-dist` | 面板静态文件来源目录（打包 / 测试用） |
| `MIHOMO_DATA_DIR` | 由脚本位置推导 | 数据目录（`cmd/main` 传 `TRIM_PKGVAR`） |
| `MIHOMO_APP_VERSION` | `1.2.4` | 状态页显示的应用版本 |
| `MIHOMO_STATUS_KEY` | 空（不鉴权） | 设置后写操作需带 `X-Api-Key` |
| `MIHOMO_SKIP_CONFIG_TEST` | 空 | 设为 `1` 跳过 `mihomo -t` 校验（仅排障逃生用） |
| `MIHOMO_CORE_ARCH` | 按 `platform.machine()` | 手工指定内核热更新的资产架构 |
| `MIHOMO_REPO` | `MetaCubeX/mihomo` | 热更新查询的上游仓库 |
| `MIHOMO_GITHUB_API` / `MIHOMO_GITHUB_BASE` | 官方地址 | 指向 GitHub 镜像 |
| `MIHOMO_CMD_TIMEOUT` / `MIHOMO_START_WAIT` | `8` / `40` | `cmd/main` 单次命令超时 / 就绪等待秒数 |

</details>

## 已知限制

- **v1.1.4 起需要先配置订阅**：安装包未附带默认 `config.yaml`，不配订阅时 9090 不开放、代理只监听本机
- **订阅必须是 Clash / mihomo YAML**：Base64 节点列表、HTML 登录页、JSON 都会被拒绝并给出原因；配置了订阅后每次启动 / 手动获取都会整份重写 `config.yaml`（需要长期保留的规则写 `custom-rules.txt`）
- **端口固定为 7890 / 9090 / 9092**：订阅拉取会强制改写这几项，直接编辑 `config.yaml` 里的端口会在下次更新时被覆盖。确需改端口，用环境变量 `MIHOMO_PROXY_PORT` / `MIHOMO_API_PORT` / `MIHOMO_STATUS_PORT`（`cmd/main` 与状态页都按它们检测），不要改配置文件
- **自定义规则依赖 `💬 Ai平台` 策略组**：订阅里没有同名 proxy-group 时，注入规则后的配置无法加载。v1.1.6 起这类问题会在 `mihomo -t` 校验阶段被拦下并明确报错，**原配置保持不变**（此前是写进去之后内核加载失败）
- **内核热更新需要能访问 GitHub**：查询用 `api.github.com`（偶发 403 限流，稍后重试），下载失败会保留原内核。可用 `MIHOMO_GITHUB_API` / `MIHOMO_GITHUB_BASE` 指向镜像；`MIHOMO_CORE_ARCH` 可手工指定资产架构
- **升级 fpk 会把内核还原为打包时的版本**：热更新适用于两次发版之间跟进上游
- **状态页与局域网 API 默认无鉴权**（监听 `0.0.0.0:9092`，可触发内核更新、添加规则）。v1.1.6 起可设置 `MIHOMO_STATUS_KEY` 要求写操作带密钥（只读接口仍开放，便于监控采集）。Clash API 是否有 `secret` 取决于订阅内容。**无论如何都不要暴露到公网**
- 内核热更新最后一步会重启内核，代理中断几秒（对话框里会先说明）；面板更新只换静态文件、不重启内核
- `external-ui` 路由只在内核**启动**时注册（`PUT /configs` 热重载不会补上），所以首次挂上面板会重启内核一次；之后换面板文件不需要
- 状态页对 `config.yaml` 的解析是文本级的（正则改写顶层键、统计 `- name:`），不是完整 YAML 解析：订阅里把 `proxies` 写在 `proxy-providers` 里、或用 YAML 锚点复用节点时，「节点数」可能偏小，以 MetaCubeXD 面板显示为准
- `mihomoctl` 的订阅写入、规则覆盖、生命周期控制需要**在 NAS 上以应用用户运行**（本地模式）；`--remote` 模式下这些会受 API 密钥约束

## 文档

- [使用说明](docs/USER-GUIDE.md)：订阅配置、内核热更新、状态页各项、常见问题
- [v1.1.2 测试报告](docs/TEST-REPORT-v1.1.2.md)：7 项完整测试记录
- [v1.1.2 可行性报告](docs/FEASIBILITY-v1.1.2.md)：需求分析与实测链路
- [发布流程](docs/RELEASE.md)：版本规则与手工发版步骤
- [更新日志](CHANGELOG.md)

## 相关项目

- [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo)：内核（GPLv3），本应用用它的 `external-ui` 托管面板
- [MetaCubeX/metacubexd](https://github.com/MetaCubeX/metacubexd)：面板前端上游（MIT），其 release 资产 `compressed-dist.tgz` 就是内置的面板
- [metacubexd-fnos](https://github.com/techysy/metacubexd-fnos)：旧版独立面板应用（v1.2.0 起不再需要，可卸载；v1.2.3 起面板内置「← 主页」浮钮，连桌面窗口的返回路径也不需要它了）

## 许可证

- **mihomo 内核**：GPLv3（见 [`app/GPL-3.0.txt`](app/GPL-3.0.txt)），源码见 [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo)；本项目不修改内核源码
- **本应用**（manifest / cmd / status_server.py / 配置）：MIT

两部分说明均在 [LICENSE](LICENSE) 中。
