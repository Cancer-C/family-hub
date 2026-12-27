# 家庭电视源自动维护中心（family-hub）

> 一个面向家庭电视的 **TVBox / 影视仓远程免维护配置中心**。  
> 采用**直播与点播完全分离的独立双工作流架构**，全部使用 GitHub 直链。电视端只需填入固定地址，后续的**源地址巡检、真实分片测速、成人/黑名单过滤、去重优选与自动发布**全部由 GitHub Actions 自动完成。

---

## 一、常用固定地址（直链）

| 用途 | 固定访问地址 |
| :--- | :--- |
| **电视 / 手机端总配置入口（点播 + 直播，推荐）** | `https://raw.githubusercontent.com/Cancer-C/family-hub/main/vod.json` |
| **优选直播源直链（Top5 线路，M3U）** | `https://raw.githubusercontent.com/Cancer-C/family-hub/main/live_top5.m3u` |

> **说明**：`vod.json` 中已自动挂载 `live_top5.m3u`，通常只需在电视软件里填 `vod.json` 这一个地址即可同时看点播和直播；若设备只看电视直播，则单独填 `live_top5.m3u`。

---

## 二、仓库文件说明

| 文件 / 目录 | 功能说明 |
| :--- | :--- |
| `live_sources.txt` | **直播源清单**。按 `名称\|网址` 填写，以 `#` 开头的行不生效。 |
| `live_updater.py` | **直播测速优选脚本**。解析播放列表、并发真实分片测速、按速度优选每个频道前 5 条线路。 |
| `.github/workflows/live_update.yml` | **直播自动化工作流**。每 2 小时（UTC `0 */2 * * *`）或手动触发执行并回写 `live_top5.m3u`。 |
| `live_top5.m3u` | 最终输出给电视端的 Top5 优选直播频道列表。 |
| `vod_sources.txt` | **点播源清单**。按 `名称\|网址` 或 `[置顶]名称\|网址` 填写，以 `#` 开头的行不生效。 |
| `sync_clbug.py` | **导航页巡检脚本**。自动抓取 `https://tvbox.clbug.com/user.php`，同步核心源最新域名到 `vod_sources.txt`。 |
| `vod_updater.py` | **点播测速与构建脚本**。拆解无 JAR 苹果 CMS 采集站、过滤成人/黑名单、真分片测速去重并生成 `vod.json`。 |
| `.github/workflows/vod_update.yml` | **点播自动化工作流**。每 6 小时（UTC `0 */6 * * *`）或手动触发，依次执行巡检与测速并回写文件。 |
| `vod.json` | 最终输出给 TVBox / 影视仓读取的总配置文件（含点播站点 + Top5 直播挂载）。 |

---

## 三、自动更新流程

1. **直播管线（每 2 小时）**：`live_update.yml` 运行 `live_updater.py`，抓取 `live_sources.txt` 中的源，测速后每个频道保留最快的前 5 条线路，自动提交 `live_top5.m3u`。
2. **点播管线（每 6 小时）**：`vod_update.yml` 先运行 `sync_clbug.py` 巡检最新源地址，再运行 `vod_updater.py` 拆解、过滤、测速并去重，自动提交 `vod_sources.txt` 与 `vod.json`。
3. **手动立即触发**：可随时在仓库 **Actions** 页面选择对应工作流，点击 **Run workflow** 立即更新。
4. **电视端生效**：在家里将电视重启或彻底退出 TVBox / 影视仓重开，即可自动拉取最新配置。

---

## 四、日常维护

- **新增或停用源**：直接编辑 `live_sources.txt` 或 `vod_sources.txt`（点播源名称前加 `[置顶]` 可强制置顶；行首加 `#` 停用）。
- **权限检查**：确保仓库 **Settings → Actions → General → Workflow permissions** 已勾选 **Read and write permissions**，保证自动回写不报 403。
- **远程急救**：若家里电视突然看不了，先在手机上看 **Actions** 是否为绿勾；若某个源失效，直接改对应 `.txt` 并手动跑一次 `Run workflow`，然后让家里重开软件即可。

---

## 五、免责声明

本项目仅用于个人家庭网络环境下的配置托管与自动化学习研究，不存储、不制作、不分发任何音视频内容。所有接口均来自公开网络，请在遵守当地法律法规的前提下合理使用。
