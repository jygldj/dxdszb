# dxdszb · 道玄电视直播源镜像

本仓库**不存 APK 代码**，只承载直播源与 TVBox 接口的镜像与发布：
文件推送到 `main` 后由 Cloudflare Pages 构建为 `https://dxdszb.pages.dev/*`，
供 APK、播放器、TVBox 拉取。

## 线路总表

| 文件 | CDN 地址 | 内容 | 来源 / 更新方式 |
|---|---|---|---|
| `live.m3u` | https://dxdszb.pages.dev/live.m3u | 央视 19 台 + 卫视 37 台（54 台 / 159 条）<br>shangyan 直链 50 台 + best-fan | Actions 每 6 小时（`sync.yml`） |
| `kulao.m3u` | https://dxdszb.pages.dev/kulao.m3u | **裤佬源**：🇨🇳央卫视频道 + 🇨🇳各省频道 + ✴️ITV直播[移动]<br>33 组 / 1227 条 | Actions 自动（`kulao.yml`：每日 cron + Sync 完成后联动） |
| `dxds.txt` | https://dxdszb.pages.dev/dxds.txt | 「日后」聚合直播源（txt，`#genre#` 分组） | 人工维护，UTF-8 无 BOM / CRLF |
| `radio.m3u` | https://dxdszb.pages.dev/radio.m3u | 广播电台直播列表（EPG 指向 `radio.gz`） | 人工维护 |
| `jiuyue/api.json` | https://dxdszb.pages.dev/jiuyue/api.json | TVBox 九月接口（点播 + 直播，含 `py/` `js/` `jar/`） | 人工维护，改后 push 生效 |
| `logo/` | https://dxdszb.pages.dev/logo/ | 自建台标 PNG（237 张 / 8.6 MB） | 镜像自 `mytv-android/myTVlogo`，人工维护 |

配套 EPG：`https://dx-epg.pages.dev/epg.gz`（m3u 头 `x-tvg-url`）／`epg.xml.gz`（备用）／`radio.gz`（广播）。

## 直播源

### live.m3u（央视 + 卫视）

| 项 | 说明 |
|---|---|
| 上游 | [best-fan/iptv-sources](https://github.com/best-fan/iptv-sources) `cn_kulao.m3u8` + `cn_province.m3u8`（每日更新） |
| 下载兜底 | `raw.githubusercontent.com` 国内常不可达 → 原址 → `gh-proxy.com` → `ghfast.top` |
| 静态直链 | 每台第一条 = shangyan 公网 CDN（`shangyan-livod-cdn.cmsrict.com`，50 台，实测 100% 可播，不依赖任何上游仓库） |
| 只留 | `央视频道` / `卫视频道` 两组；福建卫视并入东南卫视 |
| 多线路 | 每台最多 3 条（同 tvg-id 多条 → 播放器自动换源）；其余按「域名线路优先于裸 IP」排 |
| 输出 | 54 台 / 159 条（央视 19 + 卫视 37，其中 4 台暂无线路：CCTV-4K、CCTV-8K、CGTN、农林卫视） |

### kulao.m3u（裤佬源）

**2026-12-18 起**，`kulao.m3u` 改用「裤佬」上游；**2027-01-01 起**旧地址
`https://iptv.445569.xyz/live.m3u` 失效，改用其 GitHub 仓库
**`https://gh-proxy.org/https://raw.githubusercontent.com/mhmdxahmd/mafly/refs/heads/main/MAfly1/mafly.m3u`**。

只保留三类分组（`group-title` **沿用源原文**，含 emoji）：

| 分组 | 条数 |
|---|---|
| `🇨🇳央卫视频道` | 66 |
| `🇨🇳各省频道`（31 个：四川 / 黑龙江 / 浙江 / 吉林 …） | 511 |
| `✴️ITV直播[移动]` | 262 |
| **合计** | **1227 条 / 33 组** |

剔除的其它分组：港澳台/香港/虎牙/斗鱼/抖音/Twitch/YY/TikTok/酷狗、
`✴️NewTV直播[移动]` `✴️内网直播[移动]` `✴️咪视界直播[移动]`、
体育 / 赛事回放 / 影视 / 动漫 / 少儿 / 音乐 / 收藏 / 日韩美 / 澳门 / 澳女篮 / TG 频道 等。

- **EPG 对齐**：`tvg-id` 取 `dx-epg`（`https://dx-epg.pages.dev/epg.gz` 的 `<channel id="...">`）。
  同名直接对齐；少数走别名表（`中国教育1台→CETV1`、`BRTV纪实科教→北京纪实科教`、
  `CGTN阿语→CGTN阿拉伯语`、`湖南卫视4K→湖南卫视` …）。地市县级台 EPG 没有的就不写 `tvg-id`。
  当前 1227 条中 327 条命中。`tvg-logo` 统一走自建镜像（见「EPG 与台标」）。
- **更新**：每天 UTC 03:17（北京时间 11:17）跑一次。
- **失败保护**：上游下载失败 / 产物不是 m3u / 条目数 < 500 → 恢复上一份 `kulao.m3u`，不写盘。

## 自动运行

| Workflow | cron（UTC） | 产物 | 说明 |
|---|---|---|---|
| `sync.yml` | `40 */6 * * *` | `live.m3u` | 每 6 小时；push 到 main 也触发（`paths-ignore` 排除产物自身，避免自触发死循环） |
| `kulao.yml` | `17 3 * * *` | `kulao.m3u` | 每天一次（UTC 03:17 = 北京 11:17，GitHub 常延迟约 7h）+ `Sync Live Sources` 完成后联动（每 6 小时兜底）；上游内容不变时不提交 |

共同的**失败保护**：

- 脚本失败或数量低于阈值（`kulao.yml` 条目 < 500 / `sync.yml` 频道 < 40）→ **不写盘**，恢复上一份产物，工作流不红；
- 产物必须含 `#EXTM3U` 头；
- **仅内容变化时提交**，无变化不提交；
- **提交信息切勿加 `[skip ci]`** —— Cloudflare Pages 会据此跳过构建，导致站点不更新；
- 想立即生效：Actions → 对应 workflow → **Run workflow**。

## 构建脚本

两个 workflow 各自调用一个纯标准库脚本（无需 pip）：

```bash
# live.m3u —— best-fan + shangyan 直链
python3 .github/scripts/build_live.py --max-lines 3 --min-channels 40 --out live.m3u

# kulao.m3u —— 裤佬源：央卫 + 各省 + ITV移动
python3 .github/scripts/build_cctv_kulao.py --out kulao.m3u
```

| 脚本 | 职责 |
|---|---|
| `build_live.py` | best-fan 两文件下载 → 频道名归一化（`CCTV-1 (1080p)`/`cctv1hd`/`CCTV1 综合` → 同一台）→ 只留央视/卫视 → shangyan 直链排首条 → 每台最多 3 条 → 输出 |
| `build_cctv_kulao.py` | 裤佬源下载 → 解析 `group-title` → 只留三类分组 → 同名/别名对齐 dx-epg 写 `tvg-id` → 保留源顺序输出（分组标题带 emoji 原样） |

## 目录结构

```
.
├── .github/
│   ├── workflows/sync.yml          # best-fan + shangyan → live.m3u
│   ├── workflows/kulao.yml          # 裤佬源 → kulao.m3u
│   └── scripts/
│       ├── build_live.py           # live.m3u 构建
│       └── build_cctv_kulao.py     # kulao.m3u 构建（裤佬源）
├── live.m3u                        # 央视 19 台 + 卫视 37 台
├── kulao.m3u                        # 裤佬源：央卫 + 各省 + ITV移动
├── dxds.txt                        # 「日后」聚合直播源（人工维护）
├── radio.m3u                       # 广播电台直播列表
├── jiuyue/api.json                 # TVBox 九月接口（含 py/ js/ jar/ img/）
├── gequ/                           # 音乐源 js（bili / kuwo / netease / qq / meting…）
├── abc.txt / smpd.txt / smpd12.txt / yifa.txt   # 历史直播源合集（人工存档）
├── 资料夹/                         # 裤佬源参考快照（本地参考用，不参与构建）
└── 最终接口.txt                     # 线路速查（部分条目已过时，以本 README 为准）
```

## EPG 与台标

- **EPG**：统一走自建 `dx-epg`（`https://dx-epg.pages.dev`）。
  m3u 播放器认 `#EXTM3U` 头的 `x-tvg-url="https://dx-epg.pages.dev/epg.gz"`；
  `jiuyue/api.json` 的 `lives` 条目 `epg` 指向 `https://dx-epg.pages.dev/epg/{date}/{name}.json`；
  广播走 `radio.gz`（约 8KB，2G 盒子友好）。
- **台标**：`live.m3u` 与 `kulao.m3u` 统一走自建镜像
  `https://dxdszb.pages.dev/logo/{name}.png`（图片存本仓库 `logo/`，由 Cloudflare Pages 分发，共 237 张 / 8.6 MB）。
  （2026-12-18 弃用源给的 `epg.112114.xyz`——整台不可达；2027-01-01 弃用 gitee `myTVlogo`
  裸名库——全量 403 WAF `Access denied`，且 `raw.githubusercontent.com` 国内盒子常不可达，
  故从 `mytv-android/myTVlogo` 镜像所需台标自有化托管。央视/卫视全有；`kulao.m3u` 约 974 个
  台名中 236 个有台标，其余区县台生成脚本会自动省略 `tvg-logo`，播放器显示默认占位。）

## 与 APK / TVBox 的关系

- **APK**：`Constants.IPTV_SOURCE_URL` 指向 `https://dxdszb.pages.dev/live.m3u`，
  拉取后由 APK 内置规则重新分组（`SP.iptvSourceSkipRegroup = false` 默认关）。
- **播放器**：`dxds.txt` 为 txt 格式（`#genre#` 分组），支持该格式的播放器可直接导入。
- **TVBox**：导入 `https://dxdszb.pages.dev/jiuyue/api.json`（九月接口）。
  `jiuyue/` 内 `py/` 为 Python 源、`js/` 为 drpy 脚本、`jar/` 为站点级 spider 包。

## 分发边界（重要，勿改坏）

Cloudflare 只托管 **m3u / txt / json 文本与 png 台标**，**视频字节不经过 Cloudflare**：
播放器从 m3u 读到直链后自行直连源站 CDN。

**任何 Worker 都不得 fetch + 转发视频字节**：一是带宽不够（Cloudflare 边缘实测约 4 Mbps，
源站 CDN 10 Mbps 以上），二是违反 Cloudflare 服务条款 §2.8（免费套餐禁止转发 video 等
非 HTML 内容，可被立即 suspend；2025 上半年 CF 因 streaming 举报处置过 21,000 个账号）。

## 维护备忘

- 换源 / 改逻辑：live 看 `.github/scripts/build_live.py`，cctv 看 `.github/scripts/build_cctv_kulao.py`
  （裤佬源地址写在该脚本顶部 `SOURCE_URL`）。
- 上游失效的判断依据：Actions 摘要里的条目数 / 频道数与陈旧小时告警；本地可直接跑脚本试跑。
- 改文件前按惯例备份到本地 `_archive/`（`.gitignore` 已排除 `*.bak*`）。