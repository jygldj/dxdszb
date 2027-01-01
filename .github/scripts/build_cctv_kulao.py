#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""裤佬直播源 → kulao.m3u（央卫 + 各省 + ITV移动）

上游：https://gh-proxy.org/https://raw.githubusercontent.com/mhmdxahmd/mafly/refs/heads/main/MAfly1/mafly.m3u
（旧上游 https://iptv.445569.xyz/live.m3u 于 2027-01-01 失效，改用其 GitHub 仓库 mhmdxahmd/mafly）
只保留三类分组（group-title 沿用源原文，含 emoji —— 按要求原样输出）：

  · 🇨🇳央卫视频道          （央视 17 + 卫视 + 部分北京台/少儿台，约 66 条）
  · 🇨🇳各省频道            （🇨🇳四川频道 / 🇨🇳黑龙江频道 … 共 31 组）
  · ITV[移动]             （兼容 🍟ITV[移动] 与 ✴️ITV直播[移动]，约 265 条）

其余分组一律剔除：香港/港澳台/虎牙/斗鱼/抖音/Twitch/YY/TikTok/酷狗、
🍟NewTV[移动]、🍟内网[移动]、🍟BestTV[移动]、🍟咪视界[*]（其它“移动”组）、
体育/赛事回放/影视/动漫/少儿/音乐/收藏/日韩美/澳门/澳女篮/TG 频道 等。

tvg-id 对齐 dx-epg（https://dx-epg.pages.dev/epg.gz 的 <channel id="...">）：
  同名直接对齐；少数走别名表（中国教育1台→CETV1、BRTV纪实科教→北京纪实科教、
  CGTN阿语→CGTN阿拉伯语 …）。地市县级台 EPG 没有，就不写 tvg-id。

用法：
  python3 .github/scripts/build_cctv_kulao.py --out kulao.m3u
"""
import argparse
import gzip
import os
import re
import sys
import time
import urllib.parse
import urllib.request

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
SOURCE_URL = ('https://gh-proxy.org/https://raw.githubusercontent.com/'
              'mhmdxahmd/mafly/refs/heads/main/MAfly1/mafly.m3u')
SOURCE_FALLBACK = ('https://raw.githubusercontent.com/mhmdxahmd/mafly/'
                   'refs/heads/main/MAfly1/mafly.m3u')
EPG_URL = 'https://dx-epg.pages.dev/epg.gz'
# 台标基址：与 live.m3u 同款（自建 myTVlogo 镜像，本仓库 logo/ 由 Cloudflare Pages 分发）。
# 2026-12-18 起因 裤佬源自带的 epg.112114.xyz 台标域名整台不可达（TCP 80/443 超时）；
# 2027-01-01 gitee myTVlogo 裸名库全量 403（WAF Access denied），raw.githubusercontent.com
# 国内盒子常不可达 → 台标镜像到本仓库 logo/，文件名 <台名>.png，本地无图则不写 tvg-logo。
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOGO_DIR = os.path.join(REPO_ROOT, 'logo')
LOGO_BASE = 'https://dxdszb.pages.dev/logo/'

# 频道名 → EPG id 的别名（EPG 里没有同名 id 的这些，手工对上）
EPG_ALIAS = {
    'CGTN': 'CGTN英语',
    'CGTN阿语': 'CGTN阿拉伯语',
    'CGTN西语': 'CGTN西班牙语',
    'CGTN记录': 'CGTN纪录',
    '中国教育1台': 'CETV1',
    '中国教育2台': 'CETV2',
    'BRTV纪实科教': '北京纪实科教',
    '北京卡酷少儿': '卡酷少儿',
    '湖南卫视4K': '湖南卫视',
    '东方卫视4K': '东方卫视',
    '浙江卫视4K': '浙江卫视',
}


def log(msg):
    print(msg, flush=True)


def fetch_bytes(url, tries=3, timeout=60):
    """下载（带重试）。失败返回 None。"""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            log('  下载失败（第 %d/%d 次）：%s' % (i + 1, tries, str(e)[:90]))
            if i < tries - 1:
                time.sleep(3)
    return None


def load_epg_ids():
    """取 dx-epg 的 <channel id="..."> 集合；失败返回空集合（不致命）。"""
    raw = fetch_bytes(EPG_URL, tries=2, timeout=90)
    if not raw:
        log('  ⚠ EPG 取不到，本轮 tvg-id 留空')
        return set()
    try:
        xml = gzip.decompress(raw).decode('utf-8', 'replace')
    except Exception:
        xml = raw.decode('utf-8', 'replace')
    ids = set(re.findall(r'<channel id="([^"]+)"', xml))
    log('  EPG 频道 id：%d 个' % len(ids))
    return ids


def keep_group(g):
    """只留 央卫视频道 / 各省频道（🇨🇳XX频道） / ITV[移动]。

    ITV 组名兼容旧上游 🍟ITV[移动] 与新上游 ✴️ITV直播[移动]；
    ✴️NewTV直播[移动] / ✴️内网直播[移动] / ✴️咪视界直播[移动] 不含 ITV，仍被剔除。
    """
    if '央卫视频道' in g:
        return True
    if 'ITV' in g and '[移动]' in g:
        return True
    if g.startswith('🇨🇳') and g.endswith('频道'):
        return True
    return False


def parse_source(text):
    """解析 裤佬 m3u → [(group, name, logo, url)]（保留源顺序）。"""
    out = []
    lines = [l.rstrip('\r') for l in text.splitlines()]
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].strip()
        if line.startswith('#EXTINF'):
            head, _, disp = line.partition(',')
            attrs = dict(re.findall(r'([A-Za-z0-9-]+)="([^"]*)"', head))
            name = disp.strip() or attrs.get('tvg-name', '').strip()
            group = attrs.get('group-title', '')
            logo = attrs.get('tvg-logo', '')
            url = ''
            j = i + 1
            while j < n:
                s = lines[j].strip()
                if s.startswith('http'):
                    url = s
                    break
                if s.startswith('#EXTINF'):
                    break
                j += 1
            if url and keep_group(group) and name:
                out.append((group, name, logo, url))
            i = j if url else i + 1
        else:
            i += 1
    return out


def resolve_tid(name, ids):
    """频道名 → EPG id；对不上返回 ''。"""
    nm = name.strip()
    if nm in ids:
        return nm
    a = EPG_ALIAS.get(nm)
    if a and a in ids:
        return a
    # CCTV-1 → CCTV1 这类
    k = re.sub(r'^(CCTV)[\s\-]*(\d)', r'\1\2', nm, flags=re.I)
    k = k.replace(' ', '')
    if k in ids:
        return k
    return ''


def build(out_path, min_entries):
    log('下载 裤佬 源：%s' % SOURCE_URL)
    raw = fetch_bytes(SOURCE_URL, tries=3, timeout=90)
    if not raw:
        log('  ⚠ gh-proxy 不可达，回退直连 GitHub raw')
        raw = fetch_bytes(SOURCE_FALLBACK, tries=2, timeout=90)
    if not raw:
        log('::error::裤佬源下载失败')
        return 3
    text = raw.decode('utf-8', 'replace')
    if '#EXTM3U' not in text[:200] or '#EXTINF' not in text:
        log('::error::裤佬源内容不合格（%d 字节）' % len(raw))
        return 3
    log('  取到 %d 字节，%d 条 #EXTINF' % (len(raw), text.count('#EXTINF')))

    entries = parse_source(text)
    log('  过滤后（央卫 + 各省 + ITV移动）：%d 条' % len(entries))

    ids = load_epg_ids()

    # 去重（同组同名同地址只留一条）+ 统计
    seen = set()
    rows = []
    for g, name, logo, url in entries:
        k = (g, name, url)
        if k in seen:
            continue
        seen.add(k)
        # 台标统一走自建镜像（不走源里已失效的 epg.112114.xyz / gitee 403）
        logo_file = name + '.png'
        newlogo = LOGO_BASE + urllib.parse.quote(logo_file) if os.path.isfile(os.path.join(LOGO_DIR, logo_file)) else ''
        rows.append((g, name, newlogo, url))

    groups = []
    for r in rows:
        if r[0] not in groups:
            groups.append(r[0])

    n_tid = 0
    lines = ['#EXTM3U x-tvg-url="%s"' % EPG_URL]
    for g in groups:
        for rg, name, logo, url in rows:
            if rg != g:
                continue
            tid = resolve_tid(name, ids)
            if tid:
                n_tid += 1
            parts = ['#EXTINF:-1', 'group-title="%s"' % g]
            if tid:
                parts.append('tvg-id="%s"' % tid)
            parts.append('tvg-name="%s"' % name)
            if logo:
                parts.append('tvg-logo="%s"' % logo)
            lines.append(' '.join(parts) + ',' + name)
            lines.append(url)

    log('  分组 %d 个 / 条目 %d 条 / 命中 EPG tvg-id %d 条' % (len(groups), len(rows), n_tid))
    for g in groups:
        c = sum(1 for r in rows if r[0] == g)
        log('    %4d  %s' % (c, g))

    if len(rows) < min_entries:
        log('::error::条目数 %d < 阈值 %d，判定上游异常，不写盘' % (len(rows), min_entries))
        return 3

    body = '\n'.join(lines) + '\n'
    with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(body)
    log('已写入 %s（%d 字节）' % (out_path, len(body.encode('utf-8'))))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--min-entries', type=int, default=500)
    a = ap.parse_args()
    sys.exit(build(a.out, a.min_entries))


if __name__ == '__main__':
    main()