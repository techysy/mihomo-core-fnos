# 🚀 Mihomo Core — 飞牛 NAS 独立的 mihomo 内核代理服务

> 让飞牛 NAS 成为局域网内的**灵活代理网关**，满足日常网络场景需求

---

## 📦 简介

**Mihomo Core** 是飞牛 fnOS 上的一个**独立 mihomo（Clash Meta）内核代理服务**，开机自启，**MetaCubeXD 面板已内置** —— 一个应用就是完整的局域网代理网关，不用再装第二个面板 App。

- 🧭 **面板内置**：由内核自带能力托管在 `9090/ui/`，与 API 同源，打开即连，无需填地址
- 🖥️ 自带**状态页**（内核/面板热更新、订阅、自定义规则）
- 🔄 随飞牛**开机自启**，稳定运行
- 🧩 面板只是内核的一个静态页面，用别家 Clash 客户端连 `9090` 一样行

---

## 🎯 适用场景（日常合法需求）

**代理是日常网络工具，合法合规地服务于工作与生活：**

- 🧑‍🤝‍🧑 **跨地域访问**：比如广东的朋友需要外地节点 IP，访问异地内容、避免地域限制/地域歧视
- 💼 **办公环境运维**：日常办公需要走公司/单位的网络代理，统一出口、便于内网运维管理
- 🌐 **多地区选路**：同一业务需要不同地区出口，按规则灵活切换节点
- 🏠 **家庭网关**：全屋设备统一走 NAS 代理出口，管理方便

> ⚖️ 请遵守当地法律法规，将代理用于合法的网络访问与运维场景。

---

## ✨ 特性

| 特性 | 说明 |
|------|------|
| ⚡ 独立 mihomo 内核 | 纯服务，开机自启，稳定 |
| 📊 自带状态页 | 显示内核在线 / 版本 / 面板版本 / 节点数 / 规则数 |
| 🖱️ 页面内对话框 | 更新确认、分步进度、结果都在页面里，不再弹浏览器原生对话框 |
| 🔁 内核热更新 | 点一下就跟上游最新版，无需重新打包；失败自动保留原内核 |
| 🛡️ 配置写不坏 | 新配置先过内核 `mihomo -t` 校验，原子写入，失败回滚 |
| 🧰 命令行 mihomoctl | 状态 / 体检 / 订阅读写 / 更新 / 规则 / 日志，状态页挂了也能修 |
| 🧭 内置 MetaCubeXD | 面板随包分发，管理节点、规则、连接；点一下就能更新 |
| 🌍 局域网代理 | mixed 7890，全屋设备可走 NAS 代理 |
| 📦 geoip 预置 | 首次启动无需公网下载，开箱即用 |
| ⚖️ 协议合规 | 附 GPLv3（mihomo）+ MIT（应用） |

---

## 🔌 端口说明

| 端口 | 用途 |
|------|------|
| `7890` | 混合代理（HTTP / SOCKS5，系统代理出口） |
| `9090` | Clash API + **内置 MetaCubeXD 面板**（`/ui/`） |
| `9092` | 状态页（更新 / 订阅 / 规则等维护入口） |

---

## 📥 安装方法

### 方式一：App Center 安装（推荐）

1. 到 **[Releases 页面](https://github.com/techysy/mihomo-core-fnos/releases)** 下载最新版
   - `mihomo-core-x.x.x.fpk`（url 版）
   - 或 `mihomo-core-x.x.x-iframe.fpk`（桌面窗口版，推荐）
2. 飞牛 App Center → **手动安装** → 选择 fpk 文件
3. 安装时有**协议同意**，同意后自动完成

### 方式二：命令行安装（进阶）

```bash
# 需要 fnOS App Center 支持 install 命令
fnapp install /path/to/mihomo-core-1.0.3-iframe.fpk
```

---

## 🎯 使用教程

### 第一步：配置订阅（可选）

**App Center → Mihomo Core → 应用设置** 填订阅链接，保存后自动配置进 mihomo 内核并重启拉取节点。

### 第一步：查看内核状态

桌面打开 **Mihomo Core** → 看到状态页：
- Clash API 在线 / 离线
- 内核版本（如 v1.19.29）
- 节点数 / 规则数
- **订阅状态**（订阅 provider + 节点数）

### 第二步：打开内置的 MetaCubeXD 面板

1. 打开桌面 **Mihomo Core** 图标 —— 直接进 MetaCubeXD 面板，或浏览器直接访问：
   ```
   http://<你的NAS-IP>:9090/ui/
   ```
   面板和 API 同源，**打开就是连好的**，不用再填 API 地址
   > ⚠️ 用 NAS 的**局域网 IP**（如 `192.168.31.101`），不要用 `127.0.0.1`
2. 在面板里**添加订阅 / 节点**、切换规则、查看连接
3. 需要更新内核 / 面板、改自定义规则时，点面板右下角「**← 状态页**」浮钮（或直接打开 `http://<你的NAS-IP>:9092`）

### 第三步：设备走代理

把设备（手机/电脑）的 HTTP 代理指向 NAS：
```
代理地址：192.168.31.101
代理端口：7890
```

---

## 🖼️ 界面预览

| 状态页 | 内置 MetaCubeXD 面板 |
|--------|----------------|
| 内核在线状态、版本、节点/规则数，一键更新内核与面板 | 管理节点、规则、连接（`9090/ui/`） |

<img width="1080" height="653" alt="634201423-292c2f63-d6ca-41d0-9ef5-7476ae87c3b7" src="https://github.com/user-attachments/assets/7f1eedfe-b816-4fb9-b3be-ff7fe81516f9" />

---

## 🛠️ 常见问题（FAQ）

### Q：重装提示"端口被占用"？
卸载/重装后若提示 `9090 / 7890 / 9092` 端口被占用，是残留进程。SSH 到 NAS：

```bash
pkill -9 -f mihomo
pkill -9 -f status_server.py
fuser -k 9090/tcp 7890/tcp 9092/tcp    # 释放端口
ss -tln | grep -E ':9090|:7890|:9092'  # 确认已释放（应无输出）
```

> ⚠️ `pkill -f mihomo` 会结束**所有**命令行含 mihomo 的进程。NAS 上还跑着别的 mihomo / Clash（其他应用、Docker 容器）时，请改用 `lsof -i :9090` 找到 PID、`ps -p <PID> -o args=` 确认是本应用后再 `kill -9 <PID>`。
> v1.1.6 起应用自身的停止 / 卸载逻辑已改为只清理本应用目录的进程，先试 `cmd/main stop` 通常就够了。

### Q：状态页显示"Clash API 离线"？
- 确认内核已启动（App Center 里状态为"运行中"）
- 检查 `9090` 端口是否被占用
- 直接跑体检，一次看清哪里不对：
  ```bash
  /vol4/@appcenter/mihomo-core/mihomoctl doctor
  ```

### Q：面板打不开 / 页面空白？
- 地址是 `http://<NAS-IP>:9090/ui/`（注意末尾 `/ui/`），用局域网 IP 不要用 `127.0.0.1`
- 状态页「面板版本」显示「未安装」→ 点它装一下即可；显示版本但打不开 → 内核需要重启一次（`external-ui` 路由只在内核启动时注册），在状态页点「内核版本」走一次更新，或应用中心重启
- 确认 9090 端口可达（局域网内其他设备能访问 NAS）

### Q：更新订阅后提示"新配置校验未通过"？
订阅内容有问题（缺策略组、节点字段不合法、返回的是 HTML 登录页或 Base64 节点列表）。
**原配置没有被改动**，按提示的原因处理订阅侧后重试即可。

### Q：命令行怎么用？
随包附带 `mihomoctl`，在 NAS 的 SSH 终端里直接运行（不需要状态页在线）：

```bash
cd /vol4/@appcenter/mihomo-core
./mihomoctl status            # 总览
./mihomoctl doctor            # 体检
./mihomoctl sub update        # 重新拉取订阅
./mihomoctl core check        # 只查上游最新版
./mihomoctl rules add openai.com
./mihomoctl logs 200 --grep "error|fatal"
./mihomoctl --help            # 全部命令
```

---

## 📄 许可证

- **mihomo 内核**：GPLv3（见 `GPL-3.0.txt`），来源 [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo)
- **本应用**（打包脚本/状态页/配置）：MIT（见 `LICENSE`）

---

## 🔗 相关链接

- 📦 [Releases 下载](https://github.com/techysy/mihomo-core-fnos/releases)
- 🎨 [MetaCubeXD 面板上游](https://github.com/MetaCubeX/metacubexd)（已内置，无需另装）
- 📖 [项目源码](https://github.com/techysy/mihomo-core-fnos)
- ⚙️ [mihomo 内核](https://github.com/MetaCubeX/mihomo)

---

> 💡 有任何问题或建议，欢迎在 GitHub Issues 反馈！
>
> 🌟 觉得好用的话，欢迎给项目点个 **Star** 支持一下，感谢！

<a href="https://github.com/techysy/mihomo-core-fnos" target="_blank">
  <img src="https://img.shields.io/github/stars/techysy/mihomo-core-fnos?style=for-the-badge&logo=github" alt="GitHub stars" />
</a>
