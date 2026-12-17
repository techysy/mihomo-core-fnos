# Changelog

## [2.1.0] - 2026-12-17

### 家族设计语言重构、全平台自适应排版、独立自定义规则组与拖拽浮钮升级

- **状态页家族设计语言重构（`app/status_server.py`）**：
  - 对齐家族设计语言，引入 CSS 变量与四态外观切换（**跟随系统 / 亮色 / 暗色 / 狂野派 Neo-Brutalism**，持久化至 `localStorage['mihomo-core-theme']` 并防闪烁预加载），并修复狂野派主题危险按钮对比度及各主题选项可读性。
  - 顶栏 `.head` 采用品牌 SVG 角标 + 标题副栏 + 「全平台接入与使用提示」胶囊入口 + 右上角聚合菜单（含 GitHub 项目主页与 Releases 外链）；主体采用 `.panel` 外壳 + `.toolbar` 实时呼吸灯状态条与快捷操作按钮（「订阅管理」「自定义规则」「打开 MetaCubeXD」）+ `.list` 双栏对称卡片（桌面/fnOS 窗口双栏，移动端自动收拢单栏）。
  - 修复 fnOS 桌面窗口等较矮视口下因 `align-items:center` 与负向 `translateY` 导致的顶部裁切问题，改用列向弹性容器与 `margin:auto 0`（短屏弹窗同步改为 `overflow-y:auto` 防裁切）。
  - 「全平台接入与使用提示」由主页平铺改为点击弹窗按需展示；保留底部 `.meta-tip` 面板入口与状态页工具栏入口，不再重复放置状态页浮窗按钮。
- **「自定义规则」弹窗升级与前后端健壮性加固（`app/status_server.py`）**：
  - 重构为「规则列表」与「批量编辑 / 导入」双标签页，支持结构化规则类型选择、网址域名自动提取、`no-resolve` 勾选、常用预设一键导入、搜索过滤、行内编辑与排序；
  - 加固前端请求超时与断连状态提示、输入法组合态回车防误关、清除订阅二次确认与操作防连点锁，以及后端规则格式校验与错误过滤。
- **MetaCubeXD 面板浮钮拖拽增强（`app/status_server.py`）**：
  - 面板内「← 状态页」浮钮新增六点抓手图标 `.mh-grip`（顶栏停靠时自动隐藏）、拦截原生 `dragstart` 并改由 `window` 级监听 `pointermove`/`pointerup`/`pointercancel`，支持自由拖拽定位（`localStorage['mihomo-core-home-pos']` 持久化）与右键复位。
- **内核策略、订阅计数与系统代理修复（`app/core_manager.py` / `app/mihomoctl` / `desktop/`）**：
  - 兼容流式 `proxies:` 节点计数，新增独立自定义规则策略组并自动迁移旧版 `💬 Ai平台` 规则。
  - 修复外部系统代理识别、备份与关闭时恢复机制，并在桌面托盘侧同步兼容。
- **文档与 CI 矩阵完善**：
  - 精简 `README.md` / `README.en.md` 并拆出 `docs/CLI-AND-API.md`、`docs/USER-GUIDE.md`、`docs/RELEASE.md`；补充 `desktop/icon.png`、PyPI/winget/Homebrew workflow 与 Windows UTF-8 测试修复。
- **测试**：`scripts/selftest.py` 扩展至 **356 项**离线全量自测，并通过多视口与四态主题无头浏览器实测验证。

## [2.0.0] - 2026-12-15

### 全平台重构：桌面轻量托盘、Docker、Linux Server、PyPI / Homebrew / winget、订阅初始化页与 Agent CLI（兼容 fnOS 1.2.6 升级）

- **仓库更名与大版本升级**：项目由 `mihomo-core-fnos` 升级更名为 `techysy/mihomo-core`，版本号从 `1.2.6` 跨代升级至 `2.0.0`（保留 fnOS `appname = mihomo-core`、`cmd/`、`app/`、`wizard/`、`config/` 与 x86/ARM（url/iframe）双变体升级链路 100% 兼容）。
- **跨平台核心与托管能力（`app/core_manager.py`）**：
  - 数据目录隔离：`MIHOMO_DATA_DIR` > fnOS `@appcenter/@appdata` > Windows `%APPDATA%\mihomo-core` > macOS/Linux `~/.mihomo-core`。
  - 支持 Linux/macOS（`.gz`）与 Windows（`.zip`）内核热更新安全解压；只读安装目录 / macOS `.app` / PyInstaller 冻结环境下自动落盘至 `DATA_DIR/bin/`，替换前先停托管进程释放文件锁。
  - 新增 `--manage-core` / `MIHOMO_MANAGE_CORE=1` 独立托管模式：自动预置 geo 数据与随包面板、无订阅时生成最小合法配置（含 `external-ui: ui` 与 `💬 Ai平台` 策略组）并守护内核进程。
- **订阅初始化向导、后续修改与全平台提示（`app/status_server.py`）**：
  - 新增 `/setup`（`/init`）独立路由与首页自适应 **「首次使用 · 订阅地址初始化」引导卡片**：未配置订阅时自动置顶引导填写与保存拉取；已配置后可随时通过「订阅」行或 `/setup` 修改、替换或清除，原有 `custom-rules.txt` 自动保留；启用 `MIHOMO_STATUS_KEY` 且未鉴权时自动防脱敏误覆盖。
  - 新增 **「全平台接入与使用提示」卡片**：依据当前 `install_channel` / `os` / `arch` / `allow_lan` 动态提示代理地址（桌面 `127.0.0.1:7890` vs 服务端 `<IP>:7890`）、数据目录路径、系统代理开关及 CLI 用法。
  - 新增 `/api/subscription`、`/api/core/control`、`/api/system_proxy` 与 `/api/shutdown` 接口，并在状态页内支持自定义规则弹窗增删。
- **轻量 Python 桌面托盘（`desktop/`）**：基于 `pystray` + `Pillow` + PyInstaller，默认仅监听 `127.0.0.1`（`MIHOMO_ALLOW_LAN=0`），首次无订阅启动自动弹出 `/setup` 引导；支持系统浏览器打开 MetaCubeXD / 状态页、一键开关系统代理（Windows WinINET / macOS `networksetup`）、允许局域网切换、Rule/Global/Direct 模式切换、开机自启与退出时自动清理系统代理。Windows / macOS 安装包同步附带控制台 `mihomoctl` 二进制。
- **CLI 保留与 Agent 调用强化（`app/mihomoctl` + `mihomo_core`）**：保留并扩展全平台 CLI（Windows/macOS 桌面包内置 `mihomoctl`、PyPI `mihomoctl` / `mihomo-core ctl`、Homebrew/Docker/Server/fnOS 原生命令），新增 `sysproxy [status|on|off]` 与 `sub` 的 `--json` 输出，补全文档独立 CLI / Agent 调用单元。
- **Docker 与 Linux Standalone Server**：新增多架构 `Dockerfile` / `docker-compose.yml`（推 `ghcr.io/techysy/mihomo-core`）及 `server/start.sh` / `mihomo-core.service`（输出 `mihomo-core-server-<ver>-linux-{amd64,arm64}.tar.gz`）。
- **包管理器与架构图**：新增 PyPI 包、Homebrew Formula 模板与 winget 清单模板及渲染工作流；同步更新 `docs/architecture-light.svg` / `docs/architecture.svg` 全平台架构图。
- **测试**：`scripts/selftest.py` 扩展 `crossplatform` 套件，`.github/workflows/tests.yml` 覆盖 Linux（x86/ARM）、Windows、macOS 四平台矩阵。

## [1.2.6] - 2026-12-13

### 修复：内置 MetaCubeXD 面板支持外网 HTTPS / FN Connect 访问

此前状态页 `:9092/ui/` 在面板就绪后直接 `302` 跳转到 `http://<host>:9090/ui/`，状态页底部链接与面板浮钮也硬编码了 `http://...:9090` / `http://...:9092`。通过 fnOS 外网 HTTPS（FN Connect / 反向代理）访问时，9090 端口未穿透且触发浏览器混合内容（Mixed Content）拦截，导致面板无法连接后端（与独立面板 `metacubexd-fnos` issue #1 同根因）：

- **同源反代面板与控制器 API**：`status_server.py`（`:9092`）新增 `/ui/*` 与 `/_api/*` 同源反向代理（支持 `GET/HEAD/POST/PUT/PATCH/DELETE/OPTIONS` 及 `WebSocket Upgrade` 101 双向透传），透传 `Authorization` 头与 `?token=` 参数，并拦截路径穿越（`..` / `%2e%2e` / `\`）。面板未挂载或内核离线时 `/ui/` 仍回落到状态页提示，不丢给用户空白页或 502。
- **动态 `/ui/config.js` 注入**：经 `:9092/ui/` 反代加载面板时，自动将 `defaultBackendURL` 指向当前同源的 `/_api`（兼容子路径前缀与 HTTPS 防混合内容回退），局域网与外网均无需暴露或直连 9090；局域网直接访问 `http://<NAS-IP>:9090/ui/` 时仍由内核直出原 `config.js`，零额外开销。
- **状态页与浮钮全链路同源**：状态页「MetaCubeXD」链接与面板「← 状态页」浮钮在代理入口下改为沿用当前 `origin` 与基准路径，不再硬编码 `http://` 或跨端口跳 `:9090` / `:9092`；直连 `:9090/ui/` 时浮钮仍跳回 `:9092/`。

### 优化：面板「返回状态页」浮钮细节与破缓存

- 浮钮返回图标改用独立 `<path>` 双线 SVG、顶栏停靠提高至 `z-index:55` 避开面板遮挡；桌面入口跳转与状态页链接附带 `?utm_v=` 版本指纹（浮钮挂载后通过 `history.replaceState` 清理），`ensure_panel_home_button()` 同步给 `index.html` / `200.html` / `404.html` 的 `config.js` 加 `?v=` 并刷新 `sw.js` 里的 `./` revision，确保升级后普通刷新即拿到新版浮钮。
- 修复 Windows 下 `_core_alive()` 调用 `os.kill(pid, 0)` 发送控制台信号的兼容性问题，改为 `OpenProcess` + `GetExitCodeProcess` 只读查询。
- `scripts/selftest.py` 补充 `/ui/*`、`/ui/config.js`、`/_api/*` REST 与 WebSocket 透传、破缓存及浮钮断言，全量自测 **264 项全过**。

## [1.2.5] - 2026-12-13

### 优化：面板「返回状态页」浮钮位置按屏宽分两套

在 1.2.4 主题化重做基础上，解决浮钮压卡片边线、被滚动条或底部导航遮挡的老毛病：

- **桌面端（≥1024px）**：实底卡片色 + `right/bottom` 外推安全边距（`28px/20px`，避开右侧滚动条与边线）；给面板滚动容器补 `padding-bottom:68px`，内容滚到底时浮钮不压最后一张卡片。
- **窄屏 / fnOS iframe（<1024px）**：用 `ResizeObserver` + `getBoundingClientRect` 实时探测顶部标题栏，浮钮自动停靠进标题栏右中（跟随标题栏高度与右内边距定位，`box-shadow` 关闭贴合栏体）；标题栏右侧剩余空间不足 96px 时折叠成纯图标胶囊。
- `syncPlace` 在挂载、`resize`、`hashchange`、`popstate` 及标题栏右侧元素尺寸变化时重算，来回切页面不飘。hover 增加箭头左移过渡，自测新增断言守住顶栏停靠与桌面端边距留白，engine 套件 123 项全过。

## [1.2.4] - 2026-12-02

### 优化：面板「返回状态页」浮钮重做，跟随面板主题

装机反馈：面板右下角的「← 状态页」浮钮太复古。原样式把背景/边框写死成半透明灰（`rgba(127,127,127,.28)`）、文字 `color:inherit`，跟 MetaCubeXD 面板自身的 DaisyUI 主题脱节，浅色下像一块脏灰、深色下发闷，hover 只是换个灰度，观感陈旧。

现改为**全部走面板的 DaisyUI v5 主题变量**（`--color-base-100/200`、`--color-base-content`、`--color-primary`）：浅色是白底细边胶囊，深色自动切成深底浅字，用户在面板里换主题（含自定义主题）浮钮一起跟着变，不再有任何写死的灰。同时加了返回箭头图标、`color-mix` 半透明毛玻璃底（老内核 webview 不支持时退回纯色）、hover 品牌色描边 + 微浮 + 平滑过渡、`focus-visible` 键盘可达、`prefers-reduced-motion` 下关动效。注入段仍幂等、端口跟随，自测断言（浮钮指根路径不死循环、重复注入不叠加）全过。

### 修复：状态页面板入口不再双开

装机反馈：在 fnOS 桌面容器里点状态页底部的「MetaCubeXD」，面板同时在容器内和浏览器新窗口打开两份。根因是 `openPanel()` 用 `window.open(..., '_blank')` 开新窗口，fnOS webview 又在当前容器内跳转，于是同一入口出现两份面板。

现改为 `location.href = PANEL_URL`，**当前窗口直接跳到面板**：fnOS 容器和浏览器里都只保留一份；面板里「← 状态页」浮钮同样在当前窗跳回 `:9092/`，来回切换不会叠窗口。状态页不再包含任何 `window.open` 调用，自测增加断言守住这条回归。

## [1.2.3] - 2026-12-01

### 面板成为主页：桌面图标直接进面板，状态页由面板浮钮返回

装机反馈：fnOS 桌面窗口里点「MetaCubeXD」后**整个窗口跟着跳到面板**，而面板自己没有回维护页的路 —— 既然日常用的就是面板，那就让它当主页。桌面图标改为直接指向面板，状态页降级为「维护页」，由面板右下角常驻浮钮进入。**独立的 metacubexd-fnos fpk 从此彻底不需要**（它原本的唯一价值就是提供一个能进面板的桌面窗口）。

- **桌面入口 `app/ui/config` 的 `url` 由 `/` 改为 `/ui/`**：复用已有的智能路由 —— 内核已挂载面板时 302 到 `http://<请求主机>:9090/ui/`（主机名沿用请求头，localhost / 域名 / LAN IP 都不会跳错）；**还没挂载时回落状态页并给「点面板版本安装」提示**，所以首次安装、面板更新中、内核没起来这些情况都不会白屏
- **面板内「← 状态页」浮钮**：注入面板 `config.js`，点击回 `http://<当前主机>:9092/`（状态页），半透明胶囊固定在右下角，`position:fixed` 所以滚动不消失，`z-index` 取最大值不被面板组件遮挡；文字/背景跟随面板明暗主题（`color:inherit` + 半透明灰）
  - **注入点选 `config.js` 而不是 `index.html`**：上游 PWA 的 `sw.js` 把 index.html 放进了 precache（revision 就是它的 md5），改磁盘上的 index.html 缓存不会失效，浮钮会被旧缓存吞掉；`config.js` 不在 precache 清单里、每次进面板同步执行，且本就是上游设计给用户改的运行时配置。SPA 各页面复用同一个 index.html 壳，注入一次全站生效（概览 / 连接 / 规则 / 日志 / 配置都有）
  - **段首分号是必需的**：上游 config.js 以无分号的 `}` 结尾，直接接 `(function(){…})()` 会被 ASI 解析成函数调用，整段静默失效（headless Chrome 实测 `Uncaught TypeError` 后修复，并用无头浏览器渲染核对过外观与位置）
  - **幂等与端口跟随**：重复执行不叠加；`MIHOMO_STATUS_PORT` 改过后重启应用会切除旧段重写（旧端口地址不留残）；面板未安装（无 config.js）时安全跳过
  - **挂载点**：随包装入（`seed_panel_files`）、面板更新（`do_update_panel`）、启动装配（`bootstrap_panel` / `mihomoctl panel prepare`）—— 最后一个是给「面板早就装好、这次升级才带注入逻辑」的存量安装补上
- **状态页底部红字**：从「打开控制面板」改为面板名「**MetaCubeXD**」（装机反馈：直接给面板的名字）。浏览器里访问 `:9092` 仍是状态页，点文字进面板；fnOS 桌面图标则直接进面板
- **命门钉成断言**：浮钮必须指向状态页根路径 `/`，绝不能是 `/ui/` —— 那样会形成 面板 → `:9092/ui/` → 302 → 面板 的**死循环**。自测同时校验「`/` 返回 200 的状态页本身」与「`PANEL_HOME_JS` 里 HOME 的端口后不带 `/ui`」，反向验证（把 HOME 改成 `/ui/`）确认这两条真能拦住

### 新增：packaging 自测套件

纯读仓库文件的静态检查，补上两处一直没人守的东西：**桌面入口 `app/ui/config`**（这个文件出过「图标开错页」的回归，且 CI 的 url / iframe 双变体会改写它的 `type` 字段）与**版本号三处一致**（`manifest` / `status_server.py` / `cmd/main` —— README 一直写着「发版前需手动同步」，靠人记，现在钉成断言）。自测共 221 项。

## [1.2.2] - 2026-11-30

### 修复：订阅更新被自己写的规则注入撑坏

装机实测（Miaogic 订阅 + 已有 custom-rules）点「订阅」刷新必失败，`mihomo -t` 报错。两处叠加的 bug：

- **provider 注入正则漏了行尾冒号**：判断 `rule-providers:` 段是否存在用 `^rule-providers\s*:`（带冒号），实际插入却用 `^rule-providers[ \t]*$`（不带冒号）——真实订阅里该行永远以冒号结尾，匹配不上，`custom:` rule-provider 从未写进已有段（仅当订阅完全没有 rule-providers 段时才走整段新建的旁路侥幸生效）。rules 里的 `RULE-SET,custom` 于是指向不存在的 rule-set，内核报 `rules[N] rule set [custom] not found`
- **注入行缩进写死两空格**：订阅把 rules 序列顶格写（`- RULE-SET,...` 与键同缩进，Miaogic 即如此）时，插入 `  - RULE-SET,...` 会让同一序列混用缩进，YAML 直接报 `did not find expected key`。注入行改为跟随块内兄弟项的实际缩进

现改为**先确保 provider 就位、再插 RULE-SET 行**（顺序即不变式）；provider 块结构识别不了（顶格映射等罕见形态）时整体跳过注入并记日志——宁可自定义规则这次不生效，也绝不留悬空 RULE-SET 把整份配置送进校验闸门外。自测补 7 项回归（此前所有用例的订阅样例都没有已存在的 block 式 `rule-providers:` 段，出 bug 的分支从未被执行过），共 202 项。

## [1.2.1] - 2026-11-30

### 调整（装机反馈）
- **状态页面板入口改回高亮文字**：底部不再用整行大按钮，改为灰色说明里嵌橙色「打开控制面板」文字链接（与 1.1.x 的引导样式一致）；仍新窗口打开，弹窗被拦时退化为当前页跳转，不会点了没反应

## [1.2.0] - 2026-11-30

### 面板内置：不再依赖独立面板 fpk，统一走内核网关

MetaCubeXD 面板改由 **mihomo 内核自带的 `external-ui`** 托管，与 Clash API 同一个端口同一个源：`http://<NAS-IP>:9090/ui/`。独立的面板应用（metacubexd-fnos，:9091）不再需要，可卸载。

- **打开即连**：面板与 API 同源，不需要再手填 API 地址（上游 MetaCubeXD 在 `defaultBackendURL` 为空时回落到 `window.location.origin`）
- **安装即用**：面板静态文件随包分发 —— 打包时下载上游 release 资产 `compressed-dist.tgz` 解到 `app/panel-dist`（约 9MB，不入库），`cmd/main` 在内核启动前复制进 `<数据目录>/ui` 并给 `config.yaml` 补 `external-ui: ui`，因此首启不必联网、也不会为挂面板多重启一次内核
- **一键更新**：状态页点「面板版本」即检查并安装/更新（`GET /api/panel_check` 只查、`POST /api/update_panel` 执行）；下载校验通过才替换，任一步失败保留原面板；换文件不重启内核、代理不中断
- **下载兜底**：直连 GitHub 失败时自动改走本机 mixed 端口（7890），可用 `MIHOMO_PANEL_PROXY` 覆盖
- **安全解压**：拒绝越界路径与符号链接/设备文件、限制解压总量（与内核 `component/updater` 的 `untgz` 同口径），单顶层目录布局（`dist/`）自动剥平；整目录原子替换，失败回滚
- **版本标记在 ui 之外**：写 `<数据目录>/ui.version` 而不是 `ui/.version` —— 内核按「目录是否为空」决定要不要自动下载，标记文件混进去会让它误判已有面板
- **订阅刷新不丢面板**：`transform_subscription` 一并强制 `external-ui`（订阅返回的是整份新配置，不强制就会随每次更新丢失）
- **桌面图标**：fnOS 每个 fpk 只能注册一个桌面图标（`desktop_applaunchname` 必须等于 `<appname>.Application`，已在 NAS 上核对 15 个已装应用确认），做不出「状态页 + 面板」两个图标。图标仍打开我们自己的状态页（`:9092/`），面板由页面内「打开控制面板」按钮**新窗口**打开（`window.open` 按当前主机名拼 `:9090/ui/`，iframe 内嵌面板会把后端探测落到 `127.0.0.1:9090` 连不上，实测踩坑后定为新窗口方案）；图标图形换用 **MetaCubeXD 官方 logo**（`app/ui/images/panel_{64,128,256}.png`，取自上游 `pwa-512x512.png`）—— 原来的深蓝底白 M 看不出是什么
- **状态页 `/ui/` 入口**：内核已挂载面板时 302 跳到 `http://<请求主机名>:9090/ui/`（主机名沿用请求头，localhost / 域名 / IPv6 都不会跳错）；尚未挂载时回落状态页并在顶部提示「点面板版本安装」，比把用户丢给一个空白页有用
- **状态页底部**：删掉 metacubexd-fnos 的 GitHub 下载链接与「填 API 地址」提示，改为「打开控制面板」按钮
- **`external-ui` 路由只在内核启动时注册**：`PUT /configs` 走 `executor.ApplyConfig`，不重新注册 `/ui`（只有启动时的 `hub.ApplyConfig → applyRoute` 会 `SetUIPath`）—— 已读 mihomo 源码确认。因此首次挂面板需要重启内核一次，代码与文档都按这条真实行为实现；重启优先用内核自带 `POST /restart`（原地 re-exec，状态页进程不受影响），`cmd/main restart` 只作兜底（它会连状态页一起停掉，进行中的请求就断了）
- **`/ui` 不受 secret 保护**：内核把 `/ui` 注册在鉴权分组之外（`hub/route/server.go`），所以面板探测与打开都不需要密钥；同时给 `clash_api` / `clash_api_strict` 补上 `Authorization`（读 `config.yaml` 顶层 `secret`），订阅带密钥时热重载与重启不再被 401 挡住

### CLI 与体检

- `mihomoctl panel version|check|update --yes|prepare`：状态（含已安装 / 已挂载）、只查上游、安装或更新、装配（`cmd/main` 启动前调用）
- `mihomoctl doctor` 的面板项改查内置面板三态（文件在位 / `/ui` 已挂载 / 版本），并给出对应修复命令；关键设置检查增加 `external-ui: ui`
- `mihomoctl panel version --json` 输出 `{ok, version, installed, served, path}`

### 修复

- **单顶层目录布局留下空壳目录**：上游若把文件放在 `dist/` 下，内层搬进 `ui/` 后外层临时目录 `panel.new/` 会空着留下，`mihomoctl doctor` 按名字把它报成「残留临时文件」；替换成功后一并清理，自测补断言
- **真实包一个文件都装不上**：用上游真实 `compressed-dist.tgz` 实测时发现，GNU tar 打出的归档含「归档根自身」成员 `./`，越界判定把它当成逃逸路径拒绝。改为按路径分量判断（丢掉空段与 `.`）并允许目标等于解压根；自测的假包同步改成带 `./` 目录项的真实结构，避免这类问题再只在线上暴露

### 变更与兼容

- **旧版独立面板可卸载**：metacubexd-fnos（:9091）不再被检测、引用或依赖；`MIHOMO_PANEL_API` 环境变量废弃，新增 `MIHOMO_PANEL_REPO` / `MIHOMO_PANEL_ASSET` / `MIHOMO_PANEL_PROXY` / `MIHOMO_PANEL_DIST`
- 数据目录新增 `ui/`（面板静态文件）与 `ui.version`（面板版本）；卸载应用仍不删数据目录
- 应用版本三处同步至 1.2.0（`manifest` / `app/status_server.py` / `cmd/main`）

### 测试

`scripts/selftest.py` 离线自测 **189 项全绿**（1.1.7 为 128 项）：新增内置面板全链路（external-ui 注入与幂等、下载→解压→原子替换、越界包拒绝且原面板完好、单顶层目录剥平、体积上限、直连失败走代理兜底、随包面板装配与版本回读、订阅改写保留 external-ui、状态三态字段）、假 Clash API 按真实内核语义建模（`/ui` 仅在启动挂载后可用、`POST /restart` 才让路由生效）、状态页 `/ui/` 的 302 与回落、页面不再出现 9091 / metacubexd-fnos 引用。另用上游真实 release 与无头 Chrome 实跑验证：状态页渲染、面板 v1.278.0 安装 161 个文件、MetaCubeXD 页面正常出图；并按 fnOS 安装后的 `target/` 布局验证 `panel prepare` 能找到随包面板且重复执行幂等。


## [1.1.7] - 2026-11-30

### 修复

- **桌面窗口图标破图**：`app/ui/config` 引用的 `images/icon_{0}.png` 自始不在包内（`app/ui/images/` 整个目录被 gitignore 排除，CI 只生成根目录的 ICON.PNG / ICON_256.PNG），fnOS 桌面标题栏一直显示破图占位。现提交 `app/ui/images/icon_{64,128,256}.png`（`scripts/gen_icon.py` 按尺寸生成，深蓝底白 M 与应用中心图标同一设计），`.gitignore` 放行该目录，打包 workflow 增加缺图标即失败的校验
- **内核版本显示 `vv1.19.34`**：mihomo Clash API `/version` 返回值自带 `v` 前缀，前端再拼一次变双 `v`。新增 `normalize_version()` 在服务端统一去前缀（`api_version` / `status_payload` / `panel_version` / `ver_tuple` 四处收敛），前端「v + 版本」逻辑不变；顺带修复热更新就绪等待 `_wait_core_ready` 拿带前缀值与去前缀期望值做全等比较、更新成功也误报「状态 API 尚未就绪」的隐藏 bug
- **面板版本「未检测到」提示不明**：MetaCubeXD 面板是独立套件（metacubexd-fnos，:9091），未安装 / 未启动 / 套件过旧（< v1.271.0 没有 `/__version` 接口）时状态页都只显示「未检测到」。状态页悬停提示与 mihomoctl doctor / panel version 文案补充明确原因与处理办法（状态页底部橙色文字直达 [releases 下载页](https://github.com/techysy/metacubexd-fnos/releases/latest)）

## [1.1.6] - 2026-11-27

### 状态页弹窗：浏览器原生 → 页面内自定义对话框

- **去掉 `confirm()`**：内核更新 / 面板更新此前用浏览器原生 `confirm`，在 fnOS 桌面里会由浏览器弹出一个跟页面样式无关、还带「192.168.x.x:9092 上的嵌入式页面显示」标题的系统框。现在全部改为页面内的模态对话框（同一套橙色主题、圆角卡片、遮罩），不再出现 `confirm` / `alert` / `prompt`
- **三段式交互**：确认（说明版本跨度、体积、是否中断代理）→ 分步进度（下载 / 解压校验 / 替换 / 重启各步骤实时打勾，数据来自 `GET /api/task_status`）→ 结果（成功绿勾 / 失败红叉 + 失败步骤定位 + 「原配置 / 原内核未被改动」提示）
- **可访问性与键盘**：`role="dialog"` + `aria-modal`，Esc 关闭确认框、回车触发主按钮、焦点自动落到主按钮并在关闭后归还；任务进行中遮罩不可点穿（防止误以为卡死而重复点）
- **并发保护**：同一时刻只允许一个更新任务，重复点击直接返回 409 并提示「已有更新任务在进行中」；页面每 5 秒刷新时若任务在跑，行内显示「更新中…」而不是把按钮变回可点

### CLI：新增 `app/mihomoctl`

零依赖命令行工具，**不依赖状态页在线**（直接 import `status_server.py` 复用同一套引擎），也可 `--remote` 走 HTTP：

```
mihomoctl status / doctor / version          总览 · 体检 · 路径与版本
mihomoctl config test|show                   内核侧 `mihomo -t` 校验 · 配置摘要
mihomoctl sub show|set|clear|update          订阅查看 / 写入 / 清除 / 拉取（可 --restart）
mihomoctl rules list|add|del|set|file        自定义规则（`file -` 从 stdin 批量覆盖）
mihomoctl core check|update --yes            内核版本检查 · 热更新
mihomoctl panel version|update --yes         面板版本 · 触发面板自更新
mihomoctl logs 200 --grep ERROR              日志尾部 + 正则过滤
mihomoctl start|stop|restart|doctor|cli      转调 cmd/main（同一套生命周期）
mihomoctl api /proxies PUT '{"path":"…"}'    直通 Clash API
```

- `doctor` 把「为什么不能用」一次列清：内核 API / 代理端口 / 状态页端口是否真在应答、内核二进制、`config.yaml` 校验结果与关键设置、订阅与节点数、自定义规则所依赖的 `💬 Ai平台` 策略组是否存在、geo 数据、面板可达性、磁盘余量与写权限、残留临时文件、上游是否有新版，每项带修复建议；`--json` 供监控采集
- 全局选项 `--json`（机器可读）、`--quiet`、`--yes`（破坏性操作确认）、`--timeout`、`--remote`、`--key`、`--data-dir`、`--port`；退出码 0 成功 / 1 失败 / 2 用法错误 / 3 连不上内核或状态页 / 4 需要 `--yes`
- 本地模式与远程模式行为一致（远程自动轮询 `task_status` 打印进度），NAS 上跑本地、办公机上跑远程都行

### 稳健性

- **写配置不再可能写坏**：`config.yaml` 改为「临时文件 + fsync + `os.replace`」原子落盘；订阅更新先写 `config.yaml.new`，**用 `mihomo -t` 校验通过才替换正式配置**，校验失败直接返回并保留原配置；热重载失败自动回滚旧配置并再次重载
- **订阅内容判定**：返回 HTML（需登录 / 被拦截）、JSON、Base64 节点列表、空响应都会给出明确原因并中止，而不是把垃圾写进 `config.yaml`
- **端口与 `allow-lan` 强制**：原实现用 `re.sub` 改写订阅里已有的行，订阅**缺行时不补**（缺 `allow-lan` 会导致局域网设备断连）。现在缺失即插入，`mixed-port` / `port` / `socks-port` / `external-controller` / `allow-lan` 五项一律强制到位
- **自定义规则注入幂等**：重复注入不再产生第二条 `RULE-SET,custom` 与重复 provider（原实现每次订阅刷新都可能追加）；规则写入同样原子化，并做类型规范化（`ip-cidr,…` → `IP-CIDR,…`）、去重、拒绝含换行 / 超长 / 空输入
- **内核热更新支持 ARM 等架构**：原实现硬编码 `mihomo-linux-amd64`，ARM 设备必然失败。现按 `platform.machine()` 映射并以上游 release 资产清单为准（`aarch64→arm64`、`armv7l→armv7/armv6`、`loongarch64`、`riscv64`、`mips64` 等），清单里没有适配包时**在下载前**就明确拒绝；可用 `MIHOMO_CORE_ARCH` 手工指定
- **下载与网络**：流式下载 + 体积上限（内核 64MB / 订阅 8MB）+ 失败重试退避，避免超大响应打爆内存；GitHub release 查询结果缓存 90 秒，一次「检查 + 更新」只打一次 API（减少 403 限流）
- **下载源不可被客户端指定**：`POST /api/update_core` 忽略请求体，只使用服务端查询到的地址（原先接受 `checked.url`，局域网内可诱导 NAS 下载并执行任意二进制）
- **任务脏状态回收**：进程被杀导致任务卡在 running 时，超过 10 分钟自动回收，不会永久占用互斥槽
- **cmd/main 生命周期**：`DATA_DIR` 未创建就 `exec 2>>` 的问题修正（原先日志重定向静默失败）；启动加 `flock`（无 flock 时用 `mkdir` 原子锁 + 脏锁回收）串行化，fnOS 并发调用不会重复拉起内核；就绪等待带超时且能识别「进程启动后立即退出」；停止与端口清理**只按本应用路径匹配**，不再 `pkill -f mihomo` / `fuser -k` 误杀同机其他 mihomo / Clash 实例；修正 `upgrade_init` → `cmd/main stop` 把自己父进程杀掉导致 fnOS 看到 137 的问题；新增 `doctor` / `cli` 子命令入口；端口从 `MIHOMO_*_PORT` 读取而非写死
- **cmd/config_callback**：订阅链接校验（必须 http/https、限长、清洗空白与 CR）、名称过滤 `|` 与换行（避免破坏 `名称|链接` 存储格式）、原子写入；保存后放**后台**拉取生效，慢订阅源不再卡住 App Center 保存
- **cmd/uninstall_callback / upgrade_init**：改为按 PID 文件 + 本应用路径精确清理，保留数据目录与配置；清理锁文件与残留临时文件
- **可选 API 密钥**：`MIHOMO_STATUS_KEY` 设置后，所有会改状态的接口需要 `X-Api-Key`（或 `?key=`，页面自动读取），只读状态接口保持开放；未授权返回 401 并在页面给出填写指引
- **HTTP 层**：请求体统一限长并读完（keep-alive 下不读完会让下一个请求错位）、坏 JSON / 数组 body / 超限 body 返回 400、非法 `tail` 参数容错、业务失败统一用 `ok:false` + 200（忙 409 / 未授权 401 / 入参 400 才用非 200，便于 `curl -f` 与监控区分）、handler 异常不再刷到 stdout
- **端口可配置**：`MIHOMO_PROXY_PORT` / `MIHOMO_API_PORT` 贯通到状态页与订阅改写；非法值回退默认而不是让状态页起不来
- **打包与换行符**：新增 `.gitattributes` 强制 `cmd/*`、`app/*.py`、`manifest` 等为 LF（Windows 上 `core.autocrlf=true` 检出会带 CRLF，NAS 上直接 `/bin/bash^M: bad interpreter`）；CI 增加权限位修正与 CRLF 检查步骤
- CLI 输出强制 UTF-8：NAS 上 `LANG=C` 时中文不再抛 `UnicodeEncodeError`
- **内核版本比较语义化**：检查更新与热更新按语义化版本元组比较（此前按字符串相等），本地版本高于上游时提示「无需更新」并阻止热更新降级，当前版本未知时给出明确提示

### 测试

- 新增 `scripts/selftest.py`：**离线自测**（不联网、不需要 NAS），用假 GitHub / 假面板 / 假内核 / 假订阅源覆盖 128 项断言 —— 订阅改写与校验闸门、原子写盘与回滚、规则注入幂等与 YAML 结构合法性、内核热更新各失败分支（截断 / 非内核内容 / 限流 / 非 JSON）、体积上限、任务互斥与脏状态回收、接口状态码约定与鉴权、keep-alive、页面不含原生弹窗、CLI 本地与远程模式及退出码。随机空闲端口 + 临时目录，可重复运行
- 新增 `.github/workflows/tests.yml`：push / PR 时在 x86 与 ARM 两个 runner 上跑语法检查、LF / NUL 检查、原生弹窗检查与上述自测
- 修掉自测过程中发现的真实缺陷：订阅里没有 `rules:` 段时注入会产生**悬空列表项**（配置无法加载）；provider 的 `path` 用双引号包裹时 Windows 路径的反斜杠会被 YAML 当转义（改为单引号标量）
- `cmd/main` 的订阅兜底路径不再自带一份改写逻辑（与状态页两份实现各自漂移正是上面那个 bug 的来源），改为直接 import `status_server` 的引擎

### 新增 / 变更接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 新增：轻量健康检查（版本、内核/面板版本、架构、是否需要密钥） |
| GET | `/api/task_status?name=` | 新增：任务分步进度（`core` / `subscription` / `panel`），供模态框轮询 |
| GET | `/api/core_check` | 新增：只查上游版本不下载（含 `arch` / `asset` / `size` / `uptodate`） |
| GET | `/api/logs?tail=` | 新增：日志尾部 |
| POST | `/api/config_test` | 新增：内核侧 `mihomo -t` 校验当前配置 |
| GET | `/api/update_subscription` | 仍可用（**已弃用**，响应带 `deprecated` 提示），推荐 `POST` |
| GET | `/api/update_core` | 仍可用（**已弃用**），推荐 `POST`；忽略请求体 |
| POST | `/api/update_subscription` | 新增 POST 形式（会改状态的动作应有的动词） |
| POST | `/api/update_core` | 新增 POST 形式；**忽略请求体**，下载源只能由服务端查询 |
| POST | `/api/custom_rules` | 支持 `action: add/remove/set` 与 `rules[]` 批量；新增 `DELETE /api/custom_rules?rule=` |
| GET | `/api/status` | 新增 `panel_version` / `custom_rules` / `arch` / `data_dir` / `proxy_port` / `api_port` / `status_port` / `tasks` / `auth` |

> 兼容性：两个更新接口保留 GET 入口（旧脚本与 cron 仍可用），只是响应里多一个 `deprecated` 字段提示改用 POST；后续版本可能移除。

## [1.1.5] - 2026-09-02

- **面板版本显示 + 一键更新**：状态页「内核状态」新增「面板版本」行（紧跟内核版本下方），显示 MetaCubeXD 面板版本（读面板 `/__version`）；点击版本号无感触发面板更新（调面板 `POST /upgrade`，面板自身下载上游 gh-pages 替换 www 并保留 config.js，不中断代理）。配合 metacubexd-fnos 的面板更新接口使用
- 新增端点：`GET /api/panel_version`（读面板版本）、`POST /api/update_panel`（触发面板更新）

## [1.1.4] - 2026-09-02

- **自定义规则独立落库**：新增独立文件 `custom-rules.txt`（DATA_DIR），用户自定义规则（AI 域名、中转站等）存于此，订阅更新**不再覆盖**。订阅刷新后通过 `type: file` rule-provider 重新注入 config.yaml（`RULE-SET,custom` + `rule-providers.custom`）。状态页手动获取（`_update_subscription`）与启动自动应用（`apply_subscription`）两条路径均已覆盖
- **局域网规则 API**：新增 `GET /api/custom_rules`（查看）与 `POST /api/custom_rules`（添加，body `{"rule":"example.ai"}`，自动规范化并热重载），供 agent / 脚本快速添加自定义规则

## [1.1.2] - 2026-08-25

- **订阅更新强制 allow-lan: true**：订阅源返回 `allow-lan: false` 时自动改写为 `true`（缺行则追加），修复每次更新订阅后局域网设备断连问题。状态页手动获取（`_update_subscription`）与启动自动应用（`apply_subscription`）两条路径均已覆盖
- **内核热更新**：状态页品牌行新增「内核 v1.19.x」可点击文字，点击确认后自动 GitHub 查 latest → 下载 → 解压校验 → 原子替换二进制 → 重启内核进程，无需重新打包发版。任何一步失败均保留原内核
- 新增 `/api/update_core` 端点；详见 `docs/FEASIBILITY-v1.1.2.md` 可行性报告

## [1.1.1] - 2026-08-18

- 状态页订阅状态文案优化（简化显示，保留手动更新功能）
- 状态页容器加宽到 1200px + 内容垂直居中

## [1.1.0] - 2026-08-18

- **合并上游 mihomo Meta v1.19.30**（从 v1.19.29 升级）
- **修复启动脚本 cmd/main 关键 bug**：
  - 修复端口被占用时 `start()` 提前返回导致 status page 不启动（fnOS 报 `status_page=no`）
  - 移除 `set -e`（errexit），避免 curl/pkill 失败导致脚本提前退出
  - `status()` 增加端口探测 fallback，PID 文件丢失时仍能正确检测
  - `start_status()` 增加端口占用检测，避免重复启动
  - `stop()` / `stop_status()` 中 pkill 统一加 `|| true`
- **订阅状态文字改为可点击手动获取**（去掉独立按钮）
- **状态色逻辑**：未配置=灰 / 有节点=绿(显示节点数) / 无节点=灰(可点击重试)
- **首次配置自动获取**

## [1.0.6] - 2026-08-17

- **状态页新增「手动获取订阅」按钮**：点按钮触发订阅拉取（clash.meta UA → 完整 YAML）→ 写 config.yaml → Clash API 热重载，无需重启进程；显示拉取节点数
- **前端版本号对齐**：status_server.py / cmd/main 的 APP_VERSION 默认值对齐到 1.0.6，修复版本号落后 1 的问题
- 内置 mihomo Meta v1.19.29 (x86_64) + geoip 预置

## [1.0.5] - 2026-08-13

- **修复品牌 logo 截取**：状态页居中基础上向上偏移由 `-10%` 调为 `-5%`（移动端 `-8%`→`-3%`），logo 完整显示

## [1.0.4] - 2026-08-13

- **状态页垂直居中 + 向上偏移 10%**（桌面），移动端适配（@media 600px）
- **文案调整**：MetaCubeXD 引导两行排版定稿，去掉多余句号
- **移动端适配**：缩小 padding/字号，避免说明文字被挤成 3 排
- **修复 % 转义**：CSS `translateY(-10%)` 的 `%` 与 `PAGE % dict` 格式化冲突导致状态页崩溃，改为 `%%`
- **修复 cmd/main target 路径 bug**：mihomo/状态页实际在 `${APP_DIR}/target/`，兼容 TRIM_APPDEST 各种取值
- 仅保留 iframe 版本

## [1.0.3] - 2026-08-11

- **应用设置配置订阅**：App Center 设置里填订阅链接，自动配置进 mihomo 内核（proxy-providers）
- **状态页订阅状态**：显示订阅 provider 名称 + 节点数
- 状态页文案定稿：两行排版，引导区分未装/已装 MetaCubeXD 面板
- API 地址动态获取 NAS IP，**点击复制**（带"已复制 ✓"提示）
- 状态页显示应用版本号（v1.0.3）
- 双版本打包：url 版 + iframe 版
- 卸载时彻底清理进程并释放端口（修复重装端口占用）

## [1.0.2] - 2026-08-11

- 状态页显示**应用版本号**（v1.0.2）
- 双版本打包：url 版 + iframe 版
- 卸载时彻底清理进程并释放端口（修复重装端口占用）

## [1.0.1] - 2026-08-11

- 新增自带**状态页**（:9092，桌面入口），显示内核在线/版本/节点数/规则数
- 状态页提示的 Clash API 地址改为动态获取 **NAS 局域网 IP**（修复 `127.0.0.1` 无法跨设备访问的问题）
- 遵循 **GPLv3**（mihomo 内核许可证）合规：附带 GPL-3.0.txt，安装时显示协议同意

## [1.0.0] - 2026-08-11

- 独立 mihomo 内核代理服务（自启）
- mixed 代理 `7890` + Clash API `9090`
- geoip.metadb 预置（避免内核首次启动从公网下载失败）
- 配合 MetaCubeXD 面板控制节点
