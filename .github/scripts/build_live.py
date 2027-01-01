#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""best-fan 上游聚合 → live.m3u（央视 + 卫视）

设计要点
--------
1. 上游：best-fan/iptv-sources 的 cn_cctv.m3u8 + cn_province.m3u8（每日更新）。
2. 只留央视/卫视：其它分组（地方台/港澳台/付费/轮播/体育等）全部丢弃；
   福建卫视并入东南卫视（同一台）。
3. 静态直链优先：shangyan 公网 CDN（50 台，实测 100% 可播，不依赖任何上游仓库）
   排在每台第一条；上游仓库全挂也照播。
4. 同台多线路：同一频道写多条「完全同名 + 同 tvg-id」的连续条目，
   播放器（TVBox / 酷9 / OK影视 / TiviMate）会自动合并成一路的多个备选源。
5. 镜像兜底：原址 → gh-proxy.com → ghfast.top（raw.githubusercontent.com 国内常不可达）。
6. 只做「结构校验」，不做可播性判活：Actions 在海外，海外测通/测不通都不等于国内可播。

用法：
  python3 .github/scripts/build_live.py --max-lines 3 --out live.m3u
"""
import argparse
import os
import re
import sys
import time
import urllib.parse
import urllib.request

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
EPG_URL = 'https://dx-epg.pages.dev/epg.gz'
# 台标自建镜像（从 myTVlogo 镜像到本仓库 logo/，由 Cloudflare Pages 分发）：
# 2027-01-01 gitee.com/mytv-android/myTVlogo/raw/main/img/ 全量返回 403（WAF Access denied），
# raw.githubusercontent.com 国内盒子常不可达，故自有化托管，不再依赖第三方图床。
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOGO_DIR = os.path.join(REPO_ROOT, 'logo')
LOGO_BASE = 'https://dxdszb.pages.dev/logo/'

# ---------- 上游 ----------
SOURCES = [
    ('bestfan_cctv', 'https://raw.githubusercontent.com/best-fan/iptv-sources/main/cn_cctv.m3u8'),
    ('bestfan_prov', 'https://raw.githubusercontent.com/best-fan/iptv-sources/main/cn_province.m3u8'),
]

# ---------- shangyan 公网 CDN 静态直链（实测 50 台，分片 TS 全通） ----------
# 规律 `G_<代号>-HQ/G_<代号>-HQ.m3u8`（少数台不带 -HQ）。这是静态直链，不依赖上游仓库，
# 所以「所有上游父种都挂」时依然能播。校验方式：清单必须含分片、首分片首字节 0x47
# （不存在的代号会返回 200 + 74 字节空清单，光看状态码会误判）。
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

# ---------- 央视频道：标准名 / 排序 ----------
CCTV_ORDER = [
    # (归一化 key, 显示名, EPG tvg-id, 台标文件名)
    # tvg-id / tvg-name 均对齐 https://dx-epg.pages.dev/epg.gz 里的 <channel id="...">，
    # 与 EPG 一致才有节目单（该 EPG 用大写不带横线：CCTV1 / CCTV5+ / CCTV4K）。
    # myTV 忽略 tvg-id，只按 tvg-name 匹配 EPG 首个 <display-name>；酷9/OK影视也优先认 tvg-name，
    # 因此 tvg-name 用 channel id，逗号后 disp 保留中文显示名。
    ('cctv1', 'CCTV-1 综合', 'CCTV1', 'CCTV1'),
    ('cctv2', 'CCTV-2 财经', 'CCTV2', 'CCTV2'),
    ('cctv3', 'CCTV-3 综艺', 'CCTV3', 'CCTV3'),
    ('cctv4', 'CCTV-4 中文国际', 'CCTV4', 'CCTV4'),
    ('cctv5', 'CCTV-5 体育', 'CCTV5', 'CCTV5'),
    ('cctv5+', 'CCTV-5+ 体育赛事', 'CCTV5+', 'CCTV5+'),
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

# ---------- 卫视频道：标准名 / 排序 ----------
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


# 网页/播放入口（不是流地址）：结构性剔除，无需联网判断
_WEB_URL_PAT = re.compile(
    r'(^https?://(www\.)?yangshipin\.cn/tv/home)'      # 央视频网页首页
    r'|(\.swf($|\?))'                                   # Flash 播放器
    r'|(videojs\.php)'                                  # iframe 包装页
    r'|(^https?://player\.cntv\.cn/)',                  # 央视网播放器页
    re.I)


def is_stream_url(u):
    """粗略判断一条地址是否可能是流（剔除网页/播放页这类假地址）。"""
    if not u:
        return False
    lw = u.lower()
    if not lw.startswith(('http://', 'https://')):
        return False
    return not _WEB_URL_PAT.search(u)


def _parse_h(url):
    import urllib.parse
    return (urllib.parse.urlsplit(url).hostname or '')


def _host_is_ip(u):
    h = _parse_h(u) or ''
    return bool(re.match(r'^\d{1,3}(\.\d{1,3}){3}$', h))


def shangyan_url(key):
    code = SHANGYAN.get(key)
    if not code:
        return None
    return SHANGYAN_HOST % (code, code)


def build(max_lines, min_channels, out_path):
    buckets = {}    # key -> [(url, opt)]
    seen = set()

    for src_name, src in SOURCES:
        log('下载上游[%s]：%s' % (src_name, src))
        text = fetch(src)
        if not text:
            log('  ⚠ 该源全部失败，跳过')
            continue
        for e in parse_m3u(text):
            key = norm_key(e['name'])
            if not key:
                continue
            if key not in CCTV_OK and key not in WS_ORDER:
                continue
            # 结构性过滤：网页/播放页不是流，直接不收
            if not is_stream_url(e['url']):
                continue
            dedup = (key, e['url'])
            if dedup in seen:
                continue
            seen.add(dedup)
            buckets.setdefault(key, []).append((e['url'], e['opt']))

    # ---------- shangyan 静态直链：每台第一条（去重后插最前） ----------
    added = 0
    for key in SHANGYAN:
        u = shangyan_url(key)
        if not u:
            continue
        cur = [it for it in buckets.get(key, []) if it[0] != u]
        cur.insert(0, (u, []))
        buckets[key] = cur
        added += 1
    log('shangyan 静态直链：%d 台（排每台第一条）' % added)

    # ---------- 排序（域名线路优先于裸 IP）并截断到 max_lines ----------
    for key in list(buckets):
        sy = shangyan_url(key)
        items = buckets[key]
        head = [it for it in items if it[0] == sy]
        rest = sorted((it for it in items if it[0] != sy),
                      key=lambda it: 1 if _host_is_ip(it[0]) else 0)
        buckets[key] = (head + rest)[:max_lines]

    # ---------- 输出 ----------
    cctv_meta = {row[0]: (row[1], row[2], row[3]) for row in CCTV_ORDER}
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
        logo_file = logoname + '.png'
        logo = LOGO_BASE + urllib.parse.quote(logo_file) if os.path.isfile(os.path.join(LOGO_DIR, logo_file)) else ''
        for url, opt in buckets[key]:
            logo_attr = (' tvg-logo="%s"' % logo) if logo else ''
            lines.append('#EXTINF:-1 group-title="%s" tvg-id="%s" tvg-name="%s"%s,%s'
                         % (group, tvg_id, tvg_id, logo_attr, disp))
            for o in opt:
                if o.startswith('#EXTVLCOPT') and 'user-agent' in o.lower():
                    lines.append(o)
            lines.append(url)
        count_ch += 1

    total_lines = sum(len(v) for v in buckets.values())
    log('')
    log('产出：%d 个频道 / %d 条线路' % (count_ch, total_lines))
    missing_cctv = [row[1] for row in CCTV_ORDER if row[0] not in buckets]
    if missing_cctv:
        log('  ⚠ 缺台（央视）：%s' % ', '.join(missing_cctv))
    missing_ws = [w for w in WS_ORDER if w not in buckets]
    if missing_ws:
        log('  ⚠ 缺台（卫视）：%s' % ', '.join(missing_ws))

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
    ap.add_argument('--max-lines', type=int, default=3)
    ap.add_argument('--min-channels', type=int, default=25)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    sys.exit(build(a.max_lines, a.min_channels, a.out))


if __name__ == '__main__':
    main()