#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从多个国内影视源上游聚合，只产出「央视 + 卫视」的 m3u。

设计要点
--------
1. 多源合并：任一上游挂掉仍有其他源兜底，不再单点依赖。
2. 只留央视/卫视：其余分组（地方台/港澳台/付费/轮播/体育等）全部丢弃。
3. 同台多线路：同一频道的多条线路写成「完全同名 + 同 tvg-id」的连续条目，
   播放器（TVBox / 酷9 / OK影视 / TiviMate）会自动合并成一路的多个备选源，
   线路失效时自动换下一条 —— 这正是 cctv.yml 原本的设计思路。
4. 镜像兜底：raw.githubusercontent.com 在国内经常不可达，脚本按
   原地址 → gh-proxy.com → ghfast.top 顺序尝试，保证 Actions 与国内都能取到。
5. 零交叉双轨（2026-12-16）：live.m3u 与 cctv.m3u **完全隔离**，两边线路集合零重叠，
   互不污染：任一份挂掉，另一份不受影响；维护时只需看挂掉的那一份。
6. 只做「结构校验」，不做国内可播性硬删：Actions runner 在海外，
   海外测通/测不通都不等于国内可播，硬删会误杀。上游自身已按 response-time 排序，
   本脚本保持其顺序（快的线路排在前面）。

用法
----
  python3 build_live.py --kind cctv   --max-lines 3 --out ../cctv.m3u
  python3 build_live.py --kind all    --max-lines 3 --out ../live.m3u

known_good.json（可选，强烈建议）：
  由 probe_known_good.py 在**国内网络**实测生成，列明每台「确定能播」的线路。
  有它就把实测可播的排到第一条 —— 播放器点开即播，不再赌运气；实测确认死掉的
  线路直接剔除。没有它也能跑（退回上游顺序），只是第一條可能不通。
"""
import argparse
import json
import zlib
import os
import re
import sys
import time
import urllib.request
import urllib.error

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
EPG_URL = 'https://dx-epg.pages.dev/epg.gz'
LOGO_BASE = 'https://gitee.com/mytv-android/myTVlogo/raw/main/img/'

# ---------- 上游父种（关键设计：两份产物各认一个父种，互为备胎） ----------
# 2026-12-16 实测（国内网络，m3u8 + 首分片 TS 同步字）：
#   父种 A「best-fan」：央视 18/19 台可播、卫视 31/37 台可播  ← 唯一质量达标
#   父种 B「非 best-fan 并集」（zbds+ccsh+cs3306+bestK+hujingguang）：
#                       央视 7/21、卫视 20/37，合计 27/58 台可播  ← 上限只有这些
# 因此：live.m3u 以 A 为主、B 为备；cctv.m3u 以 B 为主、A 为备。
# 这样 A 挂了 live.m3u 仍剩 B 的线路、B 挂了 cctv.m3u 仍剩 A 的线路，不再「一起死」。
_KG_ID = {}          # 台内部 key -> tvg-id，build() 启动时填充（供库加载器用）

# 标准显示名 -> tvg-id（cctv.txt 里写的是 "CCTV-1 综合" 这种全名，norm_key 认不出带后缀的中文）
_DISPLAY_TID = {}


def _build_alias():
    if _DISPLAY_TID:
        return
    for row in CCTV_ORDER:
        _DISPLAY_TID[row[1]] = row[2]      # "CCTV-1 综合" -> "CCTV1"
        _DISPLAY_TID[row[0]] = row[2]      # "cctv1"        -> "CCTV1"
    for w in WS_ORDER:
        _DISPLAY_TID[w] = w


def resolve_tid(name):
    """频道名 -> tvg-id：先查标准名表，再走 norm_key 兜底。"""
    _build_alias()
    n = (name or '').strip()
    if n in _DISPLAY_TID:
        return _DISPLAY_TID[n]
    k = norm_key(n)
    return _KG_ID.get(k, k)

FAMILIES = {
    'A': [
        ('bestfan_cctv', 'https://raw.githubusercontent.com/best-fan/iptv-sources/main/cn_cctv.m3u8'),
        ('bestfan_prov', 'https://raw.githubusercontent.com/best-fan/iptv-sources/main/cn_province.m3u8'),
    ],
    'B': [
        ('zbds',        'https://live.zbds.top/tv/iptv4.m3u'),
        ('ccsh',        'https://raw.githubusercontent.com/CCSH/IPTV/refs/heads/main/live_lite.m3u'),
        ('cs3306',      'https://raw.githubusercontent.com/cs3306/IPTV-Sources/main/data/output/iptv_collection.m3u'),
        ('bestK',       'https://raw.githubusercontent.com/bestK/iptv/main/iptv.m3u'),
        ('hujingguang', 'https://raw.githubusercontent.com/hujingguang/ChinaIPTV/main/cnTV_AutoUpdate.m3u8'),
        ('dailyiptv',   'https://raw.githubusercontent.com/ssili126/daily-iptv/main/IPTV.m3u'),
        ('yuechan',     'https://raw.githubusercontent.com/YueChan/Live/main/IPTV.m3u'),
        ('suxuang',     'https://raw.githubusercontent.com/suxuang/myIPTV/main/ipv4.m3u'),
        ('zbefine',     'https://raw.githubusercontent.com/zbefine/iptv/main/iptv.m3u'),
    ],
}
# ---------- A 轨专用：shangyan 公网 CDN 直链（2026-12-16 实测 50 台、分片 TS 全通） ----------
# 规律 `G_<代号>-HQ/G_<代号>-HQ.m3u8`（少数台不带 -HQ）。这是静态直链，不依赖任何上游仓库，
# 因此 A 轨在「所有上游父种都挂」时依然能播。**只给 live.m3u 用，cctv.m3u 一律不带**（保证零交叉）。
# 校验方式：清单必须含分片，且首分片首字节为 TS 同步字 0x47 —— 不存在的代号会返回
# 200 + 74 字节空清单，光看状态码会误判（此坑已踩过）。
SHANGYAN_HOST = 'http://shangyan-livod-cdn.cmsrict.com/gitv_live/%s/%s.m3u8'
SHANGYAN = {
    # 央视 17 台（CCTV-16 拼不出、CGTN 拼不出）
    'cctv1':  'G_CCTV-1-HQ',  'cctv2':  'G_CCTV-2-HQ',  'cctv3':  'G_CCTV-3-HQ',
    'cctv4':  'G_CCTV-4-HQ',  'cctv5':  'G_CCTV-5-HQ',  'cctv5+': 'G_CCTV-5PLUS',
    'cctv6':  'G_CCTV-6-HQ',  'cctv7':  'G_CCTV-7-HQ',  'cctv8':  'G_CCTV-8-HQ',
    'cctv9':  'G_CCTV-9-HQ',  'cctv10': 'G_CCTV-10-HQ', 'cctv11': 'G_CCTV-11-HQ',
    'cctv12': 'G_CCTV-12-HQ', 'cctv13': 'G_CCTV-13-HQ', 'cctv14': 'G_CCTV-14-HQ',
    'cctv15': 'G_CCTV-15-HQ', 'cctv17': 'G_CCTV-17-HQ',
    # 卫视 33 台（陕西/延边/三沙/农林 拼不出）
    '北京卫视': 'G_BEIJING-HQ',     '天津卫视': 'G_TIANJIN-HQ',
    '河北卫视': 'G_HEBEI-HQ',       '山西卫视': 'G_SHANXI-HQ',
    '内蒙古卫视': 'G_NEIMENGGU',    '辽宁卫视': 'G_LIAONING-HQ',
    '吉林卫视': 'G_JILIN-HQ',       '黑龙江卫视': 'G_HEILONGJIANG-HQ',
    '东方卫视': 'G_DONGFANG-HQ',    '江苏卫视': 'G_JIANGSU-HQ',
    '浙江卫视': 'G_ZHEJIANG-HQ',    '安徽卫视': 'G_ANHUI-HQ',
    '东南卫视': 'G_DONGNAN-HQ',     '江西卫视': 'G_JIANGXI-HQ',
    '山东卫视': 'G_SHANDONG-HQ',    '河南卫视': 'G_HENAN-HQ',
    '湖北卫视': 'G_HUBEI-HQ',       '湖南卫视': 'G_HUNAN-HQ',
    '广东卫视': 'G_GUANGDONG-HQ',   '深圳卫视': 'G_SHENZHEN-HQ',
    '广西卫视': 'G_GUANGXI-HQ',     '海南卫视': 'G_HAINAN-HQ',
    '重庆卫视': 'G_CHONGQING-HQ',   '四川卫视': 'G_SICHUAN-HQ',
    '贵州卫视': 'G_GUIZHOU-HQ',     '云南卫视': 'G_YUNNAN-HQ',
    '西藏卫视': 'G_XIZANG',         '甘肃卫视': 'G_GANSU-HQ',
    '青海卫视': 'G_QINGHAI',        '宁夏卫视': 'G_NINGXIA',
    '新疆卫视': 'G_XINJIANG',       '兵团卫视': 'G_BINGTUAN',
    '厦门卫视': 'G_XIAMEN',
}
# 命中 cmsrict 的线路归属：A 轨（shangyan 生态）。B 轨见即剔除，保证零交叉。
CROSS_HOST = 'cmsrict.com'


def shangyan_url(key):
    code = SHANGYAN.get(key)
    if not code:
        return None
    return SHANGYAN_HOST % (code, code)


def host_track(url):
    """决定一条线路归哪一轨（稳定、零交叉）。

    为什么要按 host 分：不同上游仓库常常收录**同一个运营商直链**，若只按家族分，
    两份产物仍会有大量相同 URL（已实测：交集 63 条）。按 host 做稳定哈希分配后，
    同一个 CDN/主机只会出现在一轨里 —— 这才是真正的故障域隔离。
    shangyan 生态（cmsrict）强制归 A 轨。
    """
    try:
        h = _parse_h(url) or ''
    except Exception:
        h = ''
    if CROSS_HOST in h:
        return 'a'
    if not h:
        return 'a'
    return 'a' if (zlib.crc32(h.encode('utf-8')) % 2 == 0) else 'b'


def is_cross(url):
    """该线路是否属于 A 轨的 shangyan 生态。"""
    try:
        return CROSS_HOST in (_parse_h(py=url))
    except Exception:
        return CROSS_HOST in url


def _parse_h(url):
    import urllib.parse
    return (urllib.parse.urlsplit(url).hostname or '')


# 总下载列表（家族名, 源名, url）
SOURCES = [(fam, name, url) for fam, lst in FAMILIES.items() for name, url in lst]

# ---------- 央视频道：标准名 / 排序 ----------
CCTV_ORDER = [
    # (归一化 key, 显示名, EPG tvg-id, 台标文件名)
    # tvg-id 对齐 https://dx-epg.pages.dev/epg.gz 里的 <channel id="...">，
    # 与 EPG 一致才有节目单（该 EPG 用大写不带横线：CCTV1 / CCTV5+ / CCTV4K）。
    ('cctv1', 'CCTV-1 综合', 'CCTV1', 'CCTV1'),
    ('cctv2', 'CCTV-2 财经', 'CCTV2', 'CCTV2'),
    ('cctv3', 'CCTV-3 综艺', 'CCTV3', 'CCTV3'),
    ('cctv4', 'CCTV-4 中文国际', 'CCTV4', 'CCTV4'),
    ('cctv5', 'CCTV-5 体育', 'CCTV5', 'CCTV5'),
    ('cctv5+', 'CCTV-5+ 体育赛事', 'CCTV5+', 'CCTV5PLUS'),
    ('cctv6', 'CCTV-6 电影', 'CCTV6', 'CCTV6'),
    ('cctv7', 'CCTV-7 国防军事', 'CCTV7', 'CCTV7'),
    ('cctv8', 'CCTV-8 电视剧', 'CCTV8', 'CCTV8'),
    ('cctv9', 'CCTV-9 纪录', 'CCTV9', 'CCTV9'),
    ('cctv10', 'CCTV-10 科教', 'CCTV10', 'CCTV10'),
    ('cctv11', 'CCTV-11 戏曲', 'CCTV11', 'CCTV11'),
    ('cctv12', 'CCTV-12 社会与法', 'CCTV12', 'CCTV12'),
    ('cctv13', 'CCTV-13 新闻', 'CCTV13', 'CCTV13'),
    ('cctv14', 'CCTV-14 少儿', 'CCTV14', 'CCTV14'),
    ('cctv15', 'CCTV-15 音乐', 'CCTV15', 'CCTV15'),
    ('cctv16', 'CCTV-16 奥林匹克', 'CCTV16', 'CCTV16'),
    ('cctv17', 'CCTV-17 农业农村', 'CCTV17', 'CCTV17'),
    ('cctv4k', 'CCTV-4K 超高清', 'CCTV4K', 'CCTV4K'),
    ('cctv8k', 'CCTV-8K 超高清', 'CCTV8K', 'CCTV8K'),
    ('cgtn', 'CGTN', 'CGTN', 'CGTN'),
]

# ---------- 卫视频道：标准名 / 排序（集团台在前，其余按省级行政区） ----------
WS_ORDER = [
    '北京卫视', '天津卫视', '河北卫视', '山西卫视', '内蒙古卫视',
    '辽宁卫视', '吉林卫视', '黑龙江卫视',
    '东方卫视', '江苏卫视', '浙江卫视', '安徽卫视', '东南卫视',
    '江西卫视', '山东卫视', '河南卫视', '湖北卫视', '湖南卫视',
    '广东卫视', '深圳卫视', '广西卫视', '海南卫视',
    '重庆卫视', '四川卫视', '贵州卫视', '云南卫视', '西藏卫视',
    '陕西卫视', '甘肃卫视', '青海卫视', '宁夏卫视', '新疆卫视', '兵团卫视',
    '延边卫视', '厦门卫视', '三沙卫视', '农林卫视',
]

WS_ALIAS = {
    '上海卫视': '东方卫视',      # 东方卫视旧称，合并到同一台
    '福建卫视': '东南卫视',      # 福建的省级卫视即东南卫视，避免当成两台
    '湖南卫视高清': '湖南卫视',
}

CCTV_OK = {row[0] for row in CCTV_ORDER}


ALL_KEYS = []   # 由 main 填充：CCTV 顺序 + 卫视顺序


def log(msg):
    print(msg, flush=True)


def fetch(url, tries=3):
    """下载上游，原地址失败后依次用镜像。"""
    mirrors = [
        url,
        'https://gh-proxy.com/' + url,
        'https://ghfast.top/' + url,
    ]
    req_headers = {'User-Agent': UA}
    for i in range(tries):
        for m in mirrors:
            try:
                req = urllib.request.Request(m, headers=req_headers)
                with urllib.request.urlopen(req, timeout=45) as r:
                    raw = r.read()
                text = raw.decode('utf-8', 'replace')
                if '#EXTM3U' in text[:200] and text.count('#EXTINF') > 0:
                    log('  取到 %s（%d 字节，%d 条）' % (m.split('/')[2], len(raw), text.count('#EXTINF')))
                    return text
                log('  %s 内容不合格，换下一个' % m.split('/')[2])
            except Exception as e:
                log('  %s 失败：%s' % (m.split('/')[2], str(e)[:60]))
        if i < tries - 1:
            time.sleep(3)
    return None


def parse_m3u(text):
    """解析成 [{name, url, attrs, opt}]，保留 #EXTVLCOPT 之类。"""
    out = []
    lines = [l.rstrip('\r') for l in text.splitlines()]
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith('#EXTINF'):
            head, _, disp = line.partition(',')
            attrs = dict(re.findall(r'([a-zA-Z0-9-]+)="([^"]*)"', head))
            url = ''
            opts = []
            j = i + 1
            while j < len(lines):
                nxt = lines[j].strip()
                if nxt.startswith('http'):
                    url = nxt
                    break
                if nxt.startswith('#EXTINF'):
                    break
                if nxt.startswith('#EXTVLCOPT') or nxt.startswith('#EXTGRP'):
                    opts.append(nxt)
                j += 1
            if url:
                out.append({'name': disp.strip() or attrs.get('tvg-name', ''),
                            'url': url, 'attrs': attrs, 'opt': opts})
                i = j
        i += 1
    return out


def norm_key(name):
    """频道名归一化：CCTV-1 (1080p) / cctv1hd / CCTV1 综合 → cctv1"""
    n = re.sub(r'[（(].*?[)）]', '', name)          # 去括号注释
    n = n.replace(' ', '').replace('-', '').replace('_', '')
    n = re.sub(r'(高清|超清|蓝光|标清|流畅|HD|SD|1080P|720P)$', '', n, flags=re.I)
    up = n.upper()
    m = re.match(r'^CCTV(\d{1,2})(\+|PLUS|4K|8K)?$', up)
    if m:
        num = str(int(m.group(1)))
        suf = m.group(2) or ''
        if suf in ('+', 'PLUS'):
            return 'cctv%s+' % num
        if suf == '4K':
            return 'cctv%s4k' % num
        if suf == '8K':
            return 'cctv%s8k' % num
        return 'cctv%s' % num
    if up.startswith('CGTN'):
        return 'cgtn'
    # 卫视
    for ws in WS_ORDER:
        if ws in n:
            return ws
    for old, new in WS_ALIAS.items():
        if old in n:
            return new
    return ''


def load_cctv_txt(path=None):
    """读用户本地测速工具产出的 cctv.txt（txt 格式：`台名,url`，`组名,#genre#`）。

    为什么用它：Actions 在海外测不出国内实况，而这份 txt 是**用户本机实测过滤过**的
    （测速工具已按「m3u8 + 分片」筛掉死的），是最可信的 B 轨判活依据。
    格式示例：
        央视频道,#genre#
        CCTV-1 综合,http://221.7.175.154:8445/tsfile/live/1000_1.m3u8?key=...
    返回 {tvg-id: [url, ...]}，保持文件内顺序；文件不存在返回 None。
    """
    if path is None:
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (os.path.join(here, '..', '..', 'cctv.txt'),
                     os.path.join(here, 'cctv.txt'),
                     'cctv.txt'):
            if os.path.exists(cand):
                path = cand
                break
    if not path or not os.path.exists(path):
        return None
    out = {}
    cur_group = None
    try:
        for raw in open(path, encoding='utf-8', errors='replace'):
            line = raw.strip()
            if not line or line.startswith('//'):
                continue
            if line.endswith('#genre#'):
                cur_group = line.replace(',#genre#', '')
                continue
            if ',' not in line:
                continue
            name, url = line.split(',', 1)
            url = url.strip()
            if not url.lower().startswith(('http://', 'https://')):
                continue
            _build_alias()
            tid = resolve_tid(name)
            if not tid:
                continue
            out.setdefault(tid, [])
            if url not in out[tid]:
                out[tid].append(url)
        log('已载入 cctv.txt（本地测速结果）：%d 台 / %d 条'
            % (len(out), sum(len(v) for v in out.values())))
        return out or None
    except Exception as e:
        log('::warning::cctv.txt 读取失败（%s）' % e)
        return None


def load_stock_b(path=None):
    """读 B 轨专属补充库存 stock_b.json（{tvg-id: [url, ...]}）。

    来源：维护者本地针对「B 轨全无可用线路的台」做的一轮定向探测结果。
    与 cctv.txt 的区别：cctv.txt 是用户测速工具对整份 cctv.m3u 的过滤结果，
    stock_b.json 是对缺台做的补洞，两者都只含 B 轨（非 cmsrict）地址。
    """
    if path is None:
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (os.path.join(here, '..', '..', 'stock_b.json'),
                     os.path.join(here, 'stock_b.json'),
                     'stock_b.json'):
            if os.path.exists(cand):
                path = cand
                break
    if not path or not os.path.exists(path):
        return None
    try:
        d = json.load(open(path, encoding='utf-8'))
        d = {k: v for k, v in d.items() if v}
        log('已载入 stock_b.json（B 轨补洞库存）：%d 台 / %d 条'
            % (len(d), sum(len(v) for v in d.values())))
        return d
    except Exception as e:
        log('::warning::stock_b.json 读取失败（%s）' % e)
        return None


def merge_stock(kg, txt_ch):
    """把本地测速结果（cctv.txt）合并进库存：实测优先，原有库存其后退。"""
    if not txt_ch:
        return kg
    if kg is None:
        kg = {'generated': 'cctv.txt', 'channels': {}, 'dead': []}
    ch = {}
    for tid, urls in (kg.get('channels') or {}).items():
        keep = [u for u in urls if host_track(u) == 'b']     # 只留 B 轨地址
        if keep:
            ch[tid] = keep
    dead = set(kg.get('dead') or [])
    for tid, urls in txt_ch.items():
        old = []
        merged = list(urls) + [u for u in old if u not in urls]
        ch[tid] = merged
        dead -= set(urls)          # 本地刚测活，撤销历史“死”标记
    kg = dict(kg)
    kg['channels'] = ch
    kg['dead'] = sorted(dead)
    return kg


def load_known_good(path=None):
    """读 known_good.json。缺失就返回 None（退回上游顺序）。"""
    if path is None:
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (os.path.join(here, '..', '..', 'known_good.json'),
                     os.path.join(here, 'known_good.json'),
                     'known_good.json'):
            if os.path.exists(cand):
                path = cand
                break
    if not path or not os.path.exists(path):
        log('未找到 known_good.json，按上游顺序输出（首条可能不通）')
        return None
    try:
        d = json.load(open(path, encoding='utf-8'))
        log('已载入 known_good.json（实测于 %s）：%d 台有可用线路'
            % (d.get('generated', '?'), len(d.get('channels', {}))))
        return d
    except Exception as e:
        log('::warning::known_good.json 读取失败（%s），按上游顺序输出' % e)
        return None


PRIORITY = {
    # 零交叉双轨：两边**只认自己那一轨**，绝不互相借用。
    #   a（live.m3u）  = 直链 SA（shangyan）+ 父种 A（best-fan）+ 库存 SA
    #   b（cctv.m3u）  = 父种 B（独立并集）      + 库存 SB（非 cmsrict）
    'a': ['SA', 'A'],
    'b': ['SB', 'B'],    # 库存是实测可播的，必须排在未验证的父种线路之前
}
# 每轨允许出现的家族（多余的一律丢弃）
OWN = {
    'a': {'SA', 'A'},
    'b': {'B', 'SB'},
}


def inject_stock(buckets, kg, key_to_tid, profile, limit=3):
    """把历史实测可播的直链当库存补进台表（**按轨切分，绝不跨轨**）。

    库存来源 known_good.json 里混着两条轨的地址，这里按 host 归属切：
      A 轨（live.m3u）只吃 cmsrict 系（shangyan 生态）
      B 轨（cctv.m3u）只吃非 cmsrict 系
    流地址本身是 CDN/运营商直链，不依赖上游仓库存活，所以是最硬的备胎。
    """
    if not kg:
        return 0
    stock = kg.get('channels') or {}
    fam = 'SA' if profile == 'a' else 'SB'
    added = 0
    keys = list(buckets.keys()) + [k for k in ALL_KEYS if k not in buckets]
    for key in keys:
        tid = key_to_tid.get(key, key)
        urls = stock.get(tid) or []
        if not urls:
            continue
        cur = buckets.setdefault(key, [])
        have = {it[0] for it in cur}
        n = 0
        for u in urls:
            if u in have:
                continue
            if host_track(u) != profile:          # 跨轨地址一律不要
                continue
            if not is_stream_url(u):              # 网页/播放页不要
                continue
            cur.append((u, [], fam, 'stock'))
            have.add(u)
            n += 1
            added += 1
            if n >= limit:
                break
    if added:
        log('库存补入 %d 条（%s 轨专用）' % (added, profile))
    return added


def inject_shangyan(buckets, order, key_to_tid, limit=1):
    """A 轨专用：把 shangyan 静态直链插到每台最前面（点开即播，且不依赖上游仓库）。"""
    added = 0
    for key in list(SHANGYAN.keys()):
        u = shangyan_url(key)
        if not u:
            continue
        cur = buckets.setdefault(key, [])
        if key not in order:
            order.append(key)
        cur.insert(0, (u, [], 'SA', 'shangyan'))
        added += 1
    if added:
        log('shangyan 直链注入 %d 台（A 轨专用，静态直链不依赖上游）' % added)
    return added


# 网页/播放入口（不是流地址）：结构性剔除，无需联网判断
_WEB_URL_PAT = re.compile(
    r'(^https?://(www\.)?yangshipin\.cn/tv/home)'      # 央视频网页首页
    r'|(\.swf($|\?))'                                   # Flash 播放器
    r'|(videojs\.php)'                                  # iframe 包装页
    r'|(^https?://player\.cntv\.cn/)',                  # 央视网播放器页
    re.I)


def is_stream_url(u):
    """粗略判断一条地址是否可能是流（剔除网页/播放页这类假地址）。

    背景：部分聚合源会把「央视频网页首页」「Flash 播放器」当频道地址塞进 m3u，
    播放器打开只会得到一个 HTML 页面，等于把该台的首条直接废掉。
    实测依据（2026-12-16）：
      www.yangshipin.cn/tv/home  → Content-Type: text/html
      player.cntv.cn/*.swf       → application/x-shockwave-flash
      videojs.php?id=<m3u8>      → text/html（iframe 包装）
      iptv.catvod.com/catvod.php → application/vnd.apple.mpegurl（真流，保留）
    """
    if not u:
        return False
    lw = u.lower()
    if not lw.startswith(('http://', 'https://')):
        return False
    return not _WEB_URL_PAT.search(u)


def _host_is_ip(u):
    h = _parse_h(u) or ''
    return bool(re.match(r'^\d{1,3}(\.\d{1,3}){3}$', h))


def _rank_items(items):
    """同一优先级内部排序：库存/实测可播 > 域名线路 > 裸 IP 直链。

    2026-12-16 实测依据：域名类线路可播率 83–88%，裸 IP 直链只有 62–67%。
    Actions 在海外测不出国内实况，但「域名 vs 裸 IP」是稳定可用的结构信号，
    不需要探测就能把命中率抬高（cctv 轨主要靠它）。
    """
    stock = {'SA', 'SB'}
    return sorted(items, key=lambda it: (0 if it[2] in stock else 1,
                                         1 if _host_is_ip(it[0]) else 0))


def order_lines(items, tid, kg, max_lines, priority):
    """按父种优先级 + 国内实测结果排序。

    规则：
      1) 沿优先级顺序收集「实测可播」的线路，凑满 2 条放最前 —— 点开即播；
      2) 一条可播都没有时，按优先级取前 2 条；
      3) 再从下一个父种补 1 条做备胎（父种挂掉时靠它）；
      4) 其余按优先级垫后，实测判死的丢弃。
    """
    fams = {}
    for it in items:
        fams.setdefault(it[2], []).append(it)
    if not kg:
        out = []
        for f in priority:
            out += _rank_items(fams.get(f, []))
            if len(out) >= max_lines:
                break
        return out[:max_lines]

    good = (kg.get('channels') or {}).get(tid) or []
    goodset = set(good)
    rank = {u: i for i, u in enumerate(good)}
    dead = set(kg.get('dead') or [])

    def ok_list(f):
        return sorted([it for it in fams.get(f, []) if it[0] in goodset], key=lambda x: rank[x[0]])

    head = []
    for f in priority:
        head += ok_list(f)[:max(0, 2 - len(head))]
        if len(head) >= 2:
            break
    if not head:                                  # 全都没实测可播 → 按优先级 + 域名优先取
        for f in priority:
            cand = [it for it in _rank_items(fams.get(f, [])) if it[0] not in dead][:2]
            if cand:
                head = cand
                break
    used = {it[0] for it in head}
    out = list(head)
    # 备胎：下一个有实测可播线路的父种补 1 条
    for f in priority:
        if len(out) >= 3:
            break
        for it in ok_list(f):
            if it[0] not in used:
                out.append(it)
                used.add(it[0])
                break
    # 垫底
    for f in priority:
        for it in _rank_items(fams.get(f, [])):
            if len(out) >= max_lines:
                break
            if it[0] not in used and it[0] not in dead:
                out.append(it)
                used.add(it[0])
    return out[:max_lines]


def build(kind, max_lines, min_channels, out_path, profile="a"):
    global ALL_KEYS
    ALL_KEYS = [row[0] for row in CCTV_ORDER] + list(WS_ORDER)
    # 标准名索引
    cctv_meta = {row[0]: (row[1], row[2], row[3]) for row in CCTV_ORDER}
    ws_meta = {w: (w, w.replace('卫视', '卫视')) for w in WS_ORDER}

    buckets = {}   # key -> [(url, opt)]
    order = []     # 首次出现的顺序（用于全量模式补台）
    seen_url = set()
    drop_web = set()          # 被判定为网页/播放页而剔除的地址
    kg_id = {row[0]: row[2] for row in CCTV_ORDER}      # 内部 key -> tvg-id
    for w in WS_ORDER:
        kg_id[w] = w
    globals()['_KG_ID'] = kg_id                          # 供 load_cctv_txt 做名字映射

    kg = load_known_good()
    if profile == 'b':
        # B 轨判活来源按可信度排序：用户本地测速 cctv.txt > 定向补洞 stock_b.json > 旧 known_good
        kg = merge_stock(kg, load_cctv_txt())
        kg = merge_stock(kg, load_stock_b())
    own = OWN.get(profile, OWN['a'])

    for fam, src_name, src in SOURCES:
        if fam not in own:          # 零交叉：不下载、不采纳别轨的父种
            continue
        log('下载上游[%s/%s]：%s' % (fam, src_name, src))
        text = fetch(src)
        if not text:
            log('  ⚠ 该源全部失败，跳过')
            continue
        for e in parse_m3u(text):
            key = norm_key(e['name'])
            if not key:
                continue
            is_cctv = key in CCTV_OK
            is_ws = key in WS_ORDER
            if not (is_cctv or is_ws):
                continue
            if kind == 'cctv' and not is_cctv:
                continue
            # 结构性过滤：网页/播放页不是流，直接不收
            if not is_stream_url(e['url']):
                drop_web.add(e['url'])
                continue
            # 零交叉：只采纳「归属本轨」的 host，另一轨的线路一概不收
            if host_track(e['url']) != profile:
                continue
            dedup = (key, e['url'])
            if dedup in seen_url:
                continue
            seen_url.add(dedup)
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append((e['url'], e['opt'], fam, src_name))

    # ---------- 自建库存 + 按父种优先级/实测结果重排 ----------
    if profile == 'a':
        inject_shangyan(buckets, order, kg_id)      # 静态直链排最前
    inject_stock(buckets, kg, kg_id, profile)
    prio = PRIORITY.get(profile, PRIORITY['a'])
    for key in list(buckets):
        tid = kg_id.get(key, key)
        buckets[key] = order_lines(buckets[key], tid, kg, max_lines, prio)

    if drop_web:
        log('剔除网页型假地址 %d 条（yangshipin 网页/swf/videojs 等）' % len(drop_web))

    # ---------- 输出 ----------
    lines = ['#EXTM3U x-tvg-url="%s"' % EPG_URL]
    count_ch = 0
    for key in ([row[0] for row in CCTV_ORDER] + WS_ORDER):
        if key not in buckets or not buckets[key]:
            continue
        if key in cctv_meta:
            disp, tvg_id, logoname = cctv_meta[key]
            group = '央视频道'
        else:
            disp = tvg_id = key
            logoname = key
            group = '卫视频道'
        logo = LOGO_BASE + logoname + '.png'
        for url, opt, _fam, _src in buckets[key]:
            lines.append('#EXTINF:-1 group-title="%s" tvg-id="%s" tvg-name="%s" tvg-logo="%s",%s'
                         % (group, tvg_id, disp, logo, disp))
            for o in opt:
                if o.startswith('#EXTVLCOPT') and 'user-agent' in o.lower():
                    lines.append(o)
            lines.append(url)
        count_ch += 1

    total_lines = sum(len(v) for v in buckets.values())
    fam_cnt = {}
    for v in buckets.values():
        for it in v:
            fam_cnt[it[2]] = fam_cnt.get(it[2], 0) + 1
    log('')
    log('产出：%d 个频道 / %d 条线路（profile %s 优先级 %s，线路来源 %s）'
        % (count_ch, total_lines, profile, '>'.join(prio),
           ' '.join('%s:%d' % kv for kv in sorted(fam_cnt.items()))))
    missing_cctv = [row[1] for row in CCTV_ORDER if row[0] not in buckets] if kind == 'cctv' else []
    if missing_cctv:
        log('  ⚠ 缺台：%s' % ', '.join(missing_cctv))
    missing_ws = [w for w in WS_ORDER if w not in buckets] if kind == 'all' else []
    if missing_ws:
        log('  ⚠ 缺台：%s' % ', '.join(missing_ws))

    if count_ch < min_channels:
        log('::error::频道数 %d < 阈值 %d，判定上游异常，不写盘' % (count_ch, min_channels))
        return 3

    body = '\n'.join(lines) + '\n'
    with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(body)
    log('已写入 %s（%d 字节）' % (out_path, len(body.encode('utf-8'))))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--kind', choices=['cctv', 'all'], default='all')
    ap.add_argument('--profile', choices=['a', 'b'], default='a',
                    help='a=主父种 best-fan（live.m3u）；b=主父种 独立并集+自建库存（cctv.m3u）')
    ap.add_argument('--max-lines', type=int, default=3)
    ap.add_argument('--min-channels', type=int, default=0)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    min_ch = a.min_channels
    if not min_ch:
        min_ch = 15 if a.kind == 'cctv' else 25
    sys.exit(build(a.kind, a.max_lines, min_ch, a.out, profile=a.profile))


if __name__ == '__main__':
    main()