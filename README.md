# dxdszb · 道玄电视直播源镜像

本仓库**不存 APK 代码**，只承载直播源与 TVBox 接口的镜像与发布：
文件推送到 `main` 后由 Cloudflare Pages 构建为 `https://dxdszb.pages.dev/*`，
供 APK、播放器、TVBox 拉取。

> **2026-12-15 换源**：`live.m3u` 与 `cctv.m3u` 的上游全部作废重建（Guovin 聚合源大面积失效、
> 自建央视频签名在 Actions 海外 IP 上签出的 token 国内一律 403）。现改为**国内多源聚合 + 只留央视/卫视**，
> 详见 [直播源](#直播源)。旧版源与 README 备份在维护者本地 `_archive/dxdszb-workflows-20261215/`。
>
> **2026-12-15 二次修订**：实测反馈 `cctv.m3u` 只有央视但流畅、`live.m3u` 可播率 0%。排查结论是
> **两份的央视线路首条 URL 一字不差**，差别只在规模（43KB/185 条 能播 vs 107KB/445 条 全灭）
> → 播放器对条目数/体积有上限。现两份统一为**每台 3 条（40KB / 167 条 / 56 台）**，
> 并新增 `known_good.json`（国内实测）把可播线路排到每台第一条。见 [首条必可播](#首条必可播known_goodjson)。
>
> **2026-12-16 B 轨增强（cctv.txt + stock_b.json）**：`cctv.m3u` 现在用**用户本机测速结果**当判活依据
> （`cctv.txt`）＋对缺台的定向补洞（`stock_b.json`），并结构性剔除网页型假地址。
> 首条可播从 70% 提升到 **91%**（51/56），零交叉仍然成立（URL/host 交集均为 0）。
>
> **2026-12-16 零交叉双轨（现行架构）**：`live.m3u` 与 `cctv.m3u` 现在**完全隔离**——
> 线路 URL 交集 0、共用主机 0，任一份挂掉另一份照常可用，维护时只修挂掉的那一份。
> `live.m3u` = **A 轨**（shangyan 直链 50 台 + best-fan 兜底）；`cctv.m3u` = **B 轨**
> （独立父种并集 + 非 shangyan 库存）。归属按 **host 稳定哈希**切分，cmsrict 强制归 A 轨。
>
> **2026-12-16 双父种改造（已被上面的零交叉双轨取代）**：原先两份产物共用同一父种，父种一挂就一起死。现改为
> **`live.m3u` 主父种 = best-fan，`cctv.m3u` 主父种 = 独立父种并集 + 自建库存**，
> 并已用「模拟父种全挂」验证：任一父种挂掉，两份产物仍各 56 台、每台首条全部可播。
> 见 [父种冗余](#父种冗余为什么父种挂了还能播)。

## 线路总表

| 文件 | CDN 地址 | 内容 | 来源 / 更新方式 |
|---|---|---|---|
| `live.m3u` | https://dxdszb.pages.dev/live.m3u | **A 轨**：53 台 / 156 条（每台 3 条）<br>shangyan 直链 50 台 + best-fan 兜底 | Actions 每 6 小时（`sync.yml`，`--profile a`） |
| `cctv.m3u` | https://dxdszb.pages.dev/cctv.m3u | **B 轨**：56 台 / 168 条（每台 3 条）<br>独立父种并集 + 非 shangyan 库存，**绝不含 shangyan** | Actions 每 4 小时（`cctv.yml`，`--profile b`） |
| `dxds.txt` | https://dxdszb.pages.dev/dxds.txt | 「日后」聚合直播源（txt，`#genre#` 分组） | 人工维护，UTF-8 无 BOM / CRLF |
| `radio.m3u` | https://dxdszb.pages.dev/radio.m3u | 广播电台直播列表（EPG 指向 `radio.gz`） | 人工维护 |
| `jiuyue/api.json` | https://dxdszb.pages.dev/jiuyue/api.json | TVBox 九月接口（点播 + 直播，含 `py/` `js/` `jar/`） | 人工维护，改后 push 生效 |

### 零交叉双轨（现行架构，2026-12-16）

两份产物**不是同一套上游的两个副本**，而是两条互不相干的轨：

| | A 轨 `live.m3u` | B 轨 `cctv.m3u` |
|---|---|---|
| 线路来源 | shangyan 公网 CDN 直链 50 台 + 父种 best-fan | 独立父种并集（9 个仓库）+ 非 shangyan 历史库存 |
| 是否含 shangyan | 是（50 台） | **否**（脚本按 host 强制剔除） |
| 台数 / 线路 | 53 台 / 156 条 | 56 台 / 168 条 |
| 首条可播（实测） | **94–98%** | **70%** |
| 定位 | 日常主力，点开即播 | 保命备胎，独立可活 |

**隔离机制**：每条线路按 `host` 的稳定哈希决定归属（`cmsrict.com` 强制归 A），因此
同一个 CDN / 运营商主机**只会出现在一轨里**。校验结果：URL 交集 **0**、共用主机 **0**。

**单侧故障实测**（真的把上游屏蔽后重建）：

| 场景 | `live.m3u` | `cctv.m3u` |
|---|---|---|
| 正常运行 | 53 台 / 首条 94% | 56 台 / 首条 70% |
| **A 轨父种全挂** | 52 台 / 首条 94%（shangyan 直链兜住） | 56 台 / 首条 71%（完全不受影响） |
| **B 轨父种全挂** | 53 台 / 首条 94%（不受影响） | 44 台 / 首条 86%（库存兜住） |

也就是说：**谁挂了就修谁，另一份不用动、也不会跟着坏。**

配套 EPG：`https://dx-epg.pages.dev/epg.gz`（m3u 头 `x-tvg-url`）／`epg.xml.gz`（备用）／`radio.gz`（广播）。

## 直播源

### 只留国内央视和卫视

`live.m3u` 与 `cctv.m3u` **只保留两组**：`央视频道`、`卫视频道`。
地方台、港澳台、付费、轮播、体育、音乐等分组一律丢弃；福建卫视按东南卫视归并（同一台）。
两份都是 56 台、每台 3 条，但**线路来源不同**：`live.m3u` 以 A 父种打底，`cctv.m3u` 以 B 父种 +
自建库存打底。56 台里 **33 台的首条线路来自不同父种**，另 23 台因今天不存在「非 best-fan」的
可用线路才公用同一条（现实上限，见 [父种冗余](#父种冗余为什么父种挂了还能播)）。

保留两个地址是因为 APK / TVBox / 已有播放器列表分别引用了它们；两个都可用，随便用哪个都行。

### 父种冗余（为什么父种挂了还能播）

父种 = 我们抓取线路清单的上游仓库/项目。原先两份产物共用同一个父种列表，
该父种一挂（仓停更、列表为空、CI 失败），两份产物就一起烂掉。

| 父种 | 包含 | 2026-12-16 实测覆盖 | 可播率 |
|---|---|---|---|
| **A · best-fan** | `cn_cctv.m3u8` + `cn_province.m3u8` | 央视 18/19、卫视 31/37 | 央视 72% / 卫视 42% |
| **B · 独立并集** | zbds（vbskycn）+ ccsh + cs3306 + bestK + hujingguang | 合计 27/58 台 | 各源 8%–48% |
| **S · 自建库存** | `known_good.json` 里历次实测仍可播的**直链** | 覆盖 56 台 | 100%（都是验过的） |

**S 是关键**：那些 `http://…/xxx.m3u8` 是 CDN / 运营商的直链，**不依赖任何仓库存活**。
父种仓库挂了，地址照样能播——等于把「验过的线路」存了一份自备口粮。

派单规则（`build_live.py` 的 `PRIORITY`）：

| 产物 | 父种优先级 | 含义 |
|---|---|---|
| `live.m3u` | `A > B > S` | 以 best-fan 为主，B 兜底，库存垫后 |
| `cctv.m3u` | `B > S > A` | 以独立父种 + 库存为主，best-fan 只做最后兜底 |

**「父种全挂」演练结果**（2026-12-16，模拟某个父种全部下载失败后重建）：

| 场景 | `live.m3u` | `cctv.m3u` |
|---|---|---|
| A 全挂 | 56 台 / 168 条，首条可播 100% | 56 台 / 168 条，首条可播 100% |
| B 全挂 | 56 台 / 163 条，首条可播 100% | 56 台 / 163 条，首条可播 100% |

即：**任一父种挂掉都不会「两个产物一起死」**。注意 S 库存是静态的，会随天数衰减，
所以「父种长期挂着」的兜底期限取决于上一次 `probe_known_good.py` 跑得多近。

### 上游源（2026-12-15 实测筛选，本机国内网络，m3u8 + 首分片 TS 同步字双校验）

| 源 | 角色 | 实测可播率 | 说明 |
|---|---|---|---|
| [best-fan/iptv-sources](https://github.com/best-fan/iptv-sources) `cn_cctv.m3u8` / `cn_province.m3u8` | **主源** | 央视 75% / 卫视 58% | 每日更新，分台分文件，线路按 response-time 升序 |
| [vbskycn/iptv](https://github.com/vbskycn/iptv) `https://live.zbds.top/tv/iptv4.m3u` | 副源 | 45% | 6 小时一更，国内可直连 |
| [CCSH/IPTV](https://github.com/CCSH/IPTV) `live_lite.m3u` | 补缺台 | 约 4% | 线路数量最多，只补前面源没有的台 |

**已弃用**：Guovin `ipv4.m3u`（抽样央视频道 0/10 可播）、cs3306、suxuang、zbefine、DailyIPTV、
Collect-IPTV / HerbertHe / fanmingming（路径已 404）。

**下载兜底**：`raw.githubusercontent.com` 在国内常不可达，脚本按
**原址 → `gh-proxy.com` → `ghfast.top`** 三重尝试，Actions 与国内都能取到。

### 实测效果（同机同网，2026-12-15）

| 阶段 | 央视 | 卫视 | 说明 |
|---|---|---|---|
| 换源前（Guovin） | 0/10 可播 | 4/14 可播 | 上游基本失效 |
| 换源后（每台 8–10 条） | 每台首条仅 8/19 可播 | 每台首条仅 14/37 可播 | 线路多但首条常常是死的，点开就黑屏 |
| **现版（每台 3 条 + 实测排序）** | **首条 17/19（89%）** | **首条 36/37（97%）** | 线路级 147/167（88%） |

关键认识：**播放器点开只播第一条**（能否自动换源取决于 App），所以「每台第一条是否可播」
才是体感指标——这就是新增 `known_good.json` 的原因。

### 多线路机制

同一频道写成多条**完全同名 + 同 `tvg-id`** 的连续条目（与仓内 `live.m3u` 惯例一致），
TVBox / 酷9 / OK影视 / TiviMate 会合并为一路的多个备选源，坏线自动换下一条。
线路顺序由 `known_good.json` 决定：**国内实测可播的排最前**（点开即播），实测确认死掉的剔除，
未经实测的新线路排在实测可用之后兜底。每台 3 条——够换两次源，又不至于把文件撑到播放器吃不下。

### B 轨判活来源（cctv.txt / stock_b.json）

`cctv.m3u` 的「哪条线路活着」不靠 Actions 探测（海外测不准），而靠两份本地材料：

| 文件 | 是什么 | 怎么更新 |
|---|---|---|
| `cctv.txt` | 用户本机测速工具对 `cctv.m3u` 的过滤结果（`台名,url` + `组名,#genre#`） | 重新用测速工具跑一遍 → 覆盖提交 |
| `stock_b.json` | 对「B 轨全无可用线路的台」做的定向补洞（9 台 / 14 条） | 维护者本地探测 → 更新提交 |

脚本把它们并入库存后，把实测可播的排到每台第一条。两者都只含 B 轨（非 cmsrict）地址，
所以不会破坏零交叉。

另外脚本会结构性剔除**网页型假地址**：`yangshipin.cn/tv/home`（网页首页）、`*.swf`（Flash 播放器）、
`videojs.php`（iframe 包装页）。这些是聚合源塞进来的播放页而非流，放首位等于把该台首条直接废掉。
判据来自实测 Content-Type（html / shockwave-flash），不联网、Actions 里也能用。

### 首条必可播（known_good.json）

```
.github/scripts/probe_known_good.py   # 在国内网络实测每条线路（m3u8 + 首分片 TS 同步字）
known_good.json                       # 实测结果，随仓库提交
```

`probe_known_good.py` **只在维护者本地（国内网络）跑**，不要放进 Actions：
Actions 跑在海外（Azure），大量国内 IPTV 源按地域拒绝，海外测通/不通都不等于国内可播。

刷新方法（改了上游或想重新体检时）：

```bash
python3 .github/scripts/probe_known_good.py --inputs cctv.m3u live.m3u     --out known_good.json --keep 3 --jobs 30
# 然后提交 known_good.json，下次 Actions 运行即按新结果排序
```

### `tvg-id` 与 EPG 对齐

`tvg-id` 直接对齐 `dx-epg.pages.dev/epg.gz` 的 `<channel id="...">` 写法
（**大写不带横线**：`CCTV1`、`CCTV5+`、`CCTV4K`，卫视用中文名如 `湖南卫视`），
产物 56 个 id 中 54 个命中 EPG，节目单可直接显示。
旧版写的是 `cctv1` / `CCTV-1`，与 EPG 对不上，这是本次一并修掉的旧 bug。

### 已知缺口（如实记录）

- **CCTV-4K / CCTV-8K**：所有候选源均无可用线路（4K 公网源稀缺），产物里没有这两台。
- **CCTV-16 奥林匹克**：A 父种给的线路长期不可用，现由自建库存里验过的直链兜住；
  库存失效后若上游仍无可用流，该台会变成「有线无流」。
- **23 台无法做到父种分离**：今天除 best-fan 外没有任何可用的独立线路，这 23 台的两份产物
  只能共用同一条（湖南卫视、北京卫视、江苏卫视、东方卫视 等热门台都在其中，属上游生态现实）。
- **三沙 / 厦门卫视**：曾全灭，现版已找到可用线路。
- 运营商内网源（`*.chinamobile.com` 等）只在对应运营商网络可用，公网直连不通。

### 构建脚本

所有聚合逻辑集中在 **`.github/scripts/build_live.py`**（只用 Python 标准库，无需 pip）：

```bash
# live.m3u —— 主父种 A（best-fan）
python3 .github/scripts/build_live.py --kind all --profile a --max-lines 3 --min-channels 35 --out live.m3u

# cctv.m3u —— 主父种 B（独立并集 + 自建库存）
python3 .github/scripts/build_live.py --kind all --profile b --max-lines 3 --min-channels 15 --out cctv.m3u
```

脚本职责：多源下载合并 → 频道名归一化（`CCTV-1 (1080p)` / `cctv1hd` / `CCTV1 综合` 归为同一台）
→ 只留央视/卫视 → 同台多线路 → 输出 m3u。
**只做结构校验，不做国内可播判活**——Actions runner 在海外，海外测通/不通都不等于国内可播，
硬删会误杀。判活交给本地生成的 `known_good.json`（见 [首条必可播](#首条必可播known_goodjson)），
脚本只负责按它**排序**，不联网探测。

## 自动运行

| Workflow | cron（UTC） | 产物 | 说明 |
|---|---|---|---|
| `sync.yml` | `40 */6 * * *` | `live.m3u` | 每 6 小时；push 到 main 也触发（`paths-ignore` 排除产物自身，避免自触发死循环） |
| `cctv.yml` | `17 */4 * * *` | `cctv.m3u` | 每 4 小时；主源日更、副源 6 小时更，4 小时足够跟得上；现产出央视 + 卫视 |

两个 workflow 共同的**失败保护**：

- 脚本失败或频道数低于阈值（`cctv.yml` 15 台 / `sync.yml` 35 台）→ **不写盘**，恢复上一份产物，工作流不红；
- 产物必须含 `#EXTM3U` 头，线路数过少同样回滚；
- **仅内容变化时提交**，无变化不提交；
- **提交信息切勿加 `[skip ci]`** —— Cloudflare Pages 会据此跳过构建，导致站点不更新（此前 `live.m3u` 曾因此不部署）；
- 想立即生效：Actions → 对应 workflow → **Run workflow**（可传 `max_lines`）。
- 仓库需在 Settings → Actions → General 把 Workflow permissions 设为 **Read and write**。

## 目录结构

```
.
├── .github/
│   ├── workflows/sync.yml          # 聚合央视+卫视 → live.m3u
│   ├── workflows/cctv.yml          # 聚合央视+卫视 → cctv.m3u（内容与 live.m3u 相同）
│   └── scripts/
│       ├── build_live.py           # 两个 workflow 共用的聚合脚本
│       └── probe_known_good.py     # 国内网络实测 → known_good.json（本地跑，不进 Actions）
├── live.m3u                        # 央视 19 台 + 卫视 37 台
├── cctv.m3u                        # 央视专版
├── dxds.txt                        # 「日后」聚合直播源（人工维护）
├── radio.m3u                       # 广播电台直播列表
├── jiuyue/api.json                 # TVBox 九月接口（含 py/ js/ jar/ img/）
├── gequ/                           # 音乐源 js（bili / kuwo / netease / qq / meting…）
├── cctv/                           # 央视频签名栈（历史保留，见文末「已废弃」）
├── abc.txt / smpd.txt / smpd12.txt / yifa.txt   # 历史直播源合集（人工存档）
└── 最终接口.txt                     # 线路速查（部分条目已过时，以本 README 为准）
```

## EPG 与台标

- **EPG**：统一走自建 `dx-epg`（`https://dx-epg.pages.dev`）。
  m3u 播放器认 `#EXTM3U` 头的 `x-tvg-url="https://dx-epg.pages.dev/epg.gz"`；
  `jiuyue/api.json` 的 `lives` 条目 `epg` 指向 `https://dx-epg.pages.dev/epg/{date}/{name}.json`；
  广播走 `radio.gz`（约 8KB，2G 盒子友好）。
- **台标**：统一用 gitee `myTVlogo` 裸名库
  `https://gitee.com/mytv-android/myTVlogo/raw/main/img/{name}.png`
  （原上游台标指向已宕机的 `epg.112114.xyz`，已弃用）。
  央视命名 `CCTV1.png`、`CCTV5PLUS.png`、`CCTV4K.png`；卫视用全名 `湖南卫视.png`——
  纯全名频道 gitee 库无对应文件时无图标，需另建全名图库方可覆盖。

## 与 APK / TVBox 的关系

- **APK**：`Constants.IPTV_SOURCE_URL` 指向 `https://dxdszb.pages.dev/live.m3u`，
  拉取后由 APK 内置规则重新分组（`SP.iptvSourceSkipRegroup = false` 默认关）。
  本仓库每 6 小时刷新，APK 启动即拿最新清单。
- **播放器**：`dxds.txt` 为 txt 格式（`#genre#` 分组），支持该格式的播放器可直接导入。
- **TVBox**：导入 `https://dxdszb.pages.dev/jiuyue/api.json`（九月接口）。
  `jiuyue/` 内 `py/` 为 Python 源、`js/` 为 drpy 脚本、`jar/` 为站点级 spider 包。

## 分发边界（重要，勿改坏）

Cloudflare 只托管 **m3u / txt / json 文本**，**视频字节不经过 Cloudflare**：
播放器从 m3u 读到直链后自行直连源站 CDN。

**任何 Worker 都不得 fetch + 转发视频字节**：一是带宽不够（Cloudflare 边缘实测约 4 Mbps，
源站 CDN 10 Mbps 以上），二是违反 Cloudflare 服务条款 §2.8（免费套餐禁止转发 video 等
非 HTML 内容，可被立即 suspend；2025 上半年 CF 因 streaming 举报处置过 21,000 个账号）。

## 附：央视频签名线路（已废弃，仅作存档）

`cctv.yml` 原先是**自建央视频签名**：在 Actions 里调 `bkliveinfo.ysp.cctv.cn` 现签 token
写入 `cctv.m3u`，每小时重签（`vkey_renew_interval = 14400`，URL 寿命 4 小时）。

**2026-12-15 判定此路不可行，根因是签发 IP**：央视频 CDN 按出口 IP 授权，
GitHub Actions 跑在海外（Azure），签出的 token 在国内播放器上取流会被 ACL 拦成 403
——本机抽样 CCTV-1/2/3/4/6/7 **全部 403**。⇒ 改为国内源聚合。

以下实测结论对将来若再做签名源仍有价值，故保留：

1. **取流额度按 `(token × host)` 计**：同一 token 同一 URL 第 1 次 200、第 2 次必 403，
   且 403 会连带打死该 token 的分片请求；**换 host 等于换一份额度**。
2. **签发接口从不封**（连发 80 次 80/80），稀缺的是 CDN 取流侧额度。
   ⇒ 主流程只签发、绝不碰 CDN；要发布的 token 的额度完整留给播放器。
3. **绝不对同一 URL 发两次请求**，验活必须用**一次性 token**（测完即弃）。
   旧版验活「拉列表 → 拉分片 → 再拉列表」必然触发第 2 次 403 → 验活恒失败 → 重签 → 额度烧穿 → 全灭。
4. 同频道 2.4 秒内猛打 6 次会触发**频道级突发保护**，连兄弟 token 一起封；
   额度是**滑动恢复**的（约 10 分钟）。
5. 央视网官方 CDN 的 cdrm 族（`ldncctvwbcd` / `wstvwbcd` / `cetvwbcd` 等）**全部 UDRM 加密**，
   第三方播放必花屏（ffmpeg 实测 I 帧 concealing 错误），不能作为替代源。

`cctv/` 下的 `ysp_sign.py`（TEA-CBC + 自定义 Base64 + GuardTime + CKey）、`fetch_cctv_m3u.py`、
`check_sign_sync.py` 脚本保留不删，本地有**国内网络**时可手动跑出签名源；Actions 上不再调用。

```bash
python3 cctv/fetch_cctv_m3u.py                              # 全频道（只签高清），写 cctv.m3u
python3 cctv/fetch_cctv_m3u.py --sample 5                   # 抽样体检 5 个频道（一次性 token）
python3 cctv/fetch_cctv_m3u.py --channels cctv1,cctv13       # 只签指定频道
```

## 维护备忘

- 换源 / 改逻辑只动 `.github/scripts/build_live.py` 一处，两个 workflow 自动跟随。
- 上游失效的判断依据：Actions 摘要里的**频道数**与**陈旧天数告警**；本地可用 `build_live.py` 直接试跑。
- 改文件前按惯例备份到本地 `_archive/dxdszb-<日期>/`（`.gitignore` 已排除 `*.bak*`）。