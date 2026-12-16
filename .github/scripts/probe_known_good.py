#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在**国内网络**实测已有 m3u 的每条线路，产出 known_good.json。

为什么需要这个：
--------------
上游聚合源给的线路里，同一台常有 8~10 条，但**播放器点开只播第一条**（能否自动
换源取决于 App）。所以「每台第一条是不是活的」直接决定使用体感。
这个脚本解决的就是把实测能播的排到第一条。

为什么必须本地跑、不能塞进 Actions：
--------------------------------
GitHub Actions 跑在海外（Azure），大量国内 IPTV 源会按地域拒绝，海外测通/不通
都不等于国内可播。所以：**本地（国内网络）跑一次，把结果提交进仓库**，
build_live.py 再按这份结果排序。Actions 只做聚合，不做判活。

输出格式（known_good.json）：
    {
      "generated": "2026-12-15T18:20",
      "channels": {
        "CCTV1":        ["url1", "url2", "url3"],   # 按实测可用 + 时延排序
        "湖南卫视":      ["url1", "url2"]
      },
      "dead": ["url..."]                            # 实测确认不可用的
    }

用法：
    python3 .github/scripts/probe_known_good.py --inputs cctv.m3u live.m3u \
        --out known_good.json --keep 3 --jobs 30
"""
import argparse
import json
import os
import time
import urllib.parse

import concurrent.futures as cf

try:
    import requests
    from urllib3 import disable_warnings
    disable_warnings()
except ImportError:  # 只有标准库时退回 urllib
    requests = None

UA = 'okhttp/3.8.0'
# 分片校验：TS 同步字 0x47；HLS 允许 fMP4（前 4 字节 size，第 5 字节 'ftyp'）
TS_SYNC = 0x47


def fetch(url, timeout=5, stream=False):
    """取 URL。返回 requests 响应或 None。"""
    h = {'User-Agent': UA}
    if requests:
        return requests.get(url, headers=h, timeout=timeout, stream=stream)
    import urllib.request
    req = urllib.request.Request(url, headers=h)
    return urllib.request.urlopen(req, timeout=timeout)


def probe(url, timeout=5.0):
    """测一条线路：m3u8 可取（200 + #EXTM3U）且首个分片可取且像真视频。

    返回 (ok, 耗时秒, 原因)
    """
    t0 = time.time()
    try:
        r = fetch(url, timeout=timeout)
        code = getattr(r, 'status_code', 200)
        text = r.text if hasattr(r, 'text') else r.read().decode('utf-8', 'replace')
        if code != 200:
            return False, 0, 'HTTP %s' % code
        if '#EXTM3U' not in text[:400]:
            return False, 0, 'not m3u8'
        segs = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith('#')]
        if not segs:
            return False, 0, 'no segment'
        seg = urllib.parse.urljoin(getattr(r, 'url', url), segs[0])
        r2 = fetch(seg, timeout=max(4.0, timeout - 1), stream=True)
        code2 = getattr(r2, 'status_code', 200)
        if code2 != 200:
            return False, 0, 'seg HTTP %s' % code2
        if hasattr(r2, 'raw'):
            body = r2.raw.read(512, decode_content=True) if hasattr(r2.raw, 'read') else b''
        else:
            body = r2.read(512)
        if not body:
            return False, 0, 'seg empty'
        if body[0] == TS_SYNC:
            return True, time.time() - t0, 'ts'
        if len(body) > 8 and body[4:8] == b'ftyp':
            return True, time.time() - t0, 'fmp4'
        return False, 0, 'not ts (len=%d)' % len(body)
    except Exception as e:
        return False, 0, type(e).__name__


def parse_m3u(path):
    """返回 [(tvg_id, 频道名, url)]，保持文件顺序。"""
    out = []
    tid = name = ''
    try:
        lines = open(path, encoding='utf-8-sig', errors='replace').read().splitlines()
    except Exception:
        return out
    for l in lines:
        l = l.strip()
        if l.startswith('#EXTINF'):
            tid = ''
            for k in ('tvg-id="', 'tvg-name="'):
                if k in l:
                    v = l.split(k, 1)[1].split('"', 1)[0]
                    if k.startswith('tvg-id'):
                        tid = v
                    else:
                        name = v
            if not name:
                name = l.split(',')[-1].strip()
        elif l.startswith('http') and name:
            out.append((tid or name, name, l))
            name = ''
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--inputs', nargs='+', required=True,
                    help='要实测的 m3u（可多个，按顺序取并集）')
    ap.add_argument('--out', default='known_good.json')
    ap.add_argument('--keep', type=int, default=3,
                    help='每台保留几条实测可播线路（建议 3）')
    ap.add_argument('--jobs', type=int, default=30)
    ap.add_argument('--timeout', type=float, default=5.0)
    args = ap.parse_args()

    # 频道 key：优先 tvg-id（与 build_live.py 归一化后的 key 一致），否则用频道名
    chans = {}
    seen = set()
    for p in args.inputs:
        for tid, name, url in parse_m3u(p):
            key = tid or name
            chans.setdefault(key, [])
            if url not in seen:
                seen.add(url)
                chans[key].append(url)
    total = sum(len(v) for v in chans.values())
    print('待测：%d 台 / %d 条线路（去重后）' % (len(chans), total))

    allurls = list(seen)
    t0 = time.time()
    with cf.ThreadPoolExecutor(args.jobs) as ex:
        res = {}
        for i, (u, r) in enumerate(zip(allurls, ex.map(
                lambda x: probe(x, args.timeout), allurls)), 1):
            res[u] = r
            if i % 50 == 0:
                print('  进度 %d/%d  已用 %.0fs' % (i, len(allurls), time.time() - t0))

    good = {u: r for u, r in res.items() if r[0]}
    print('可播 %d/%d（%.0fs）' % (len(good), len(allurls), time.time() - t0))

    out = {'generated': time.strftime('%Y-%m-%dT%H:%M'),
           'generator': 'probe_known_good.py (国内网络实测)',
           'channels': {}, 'dead': []}
    for u, r in res.items():
        if not r[0]:
            out['dead'].append(u)

    no_good = []
    for key, urls in chans.items():
        ok = [(res[u][1], u) for u in urls if res.get(u, (False,))[0]]
        ok.sort()
        out['channels'][key] = [u for _, u in ok][:args.keep]
        if not ok:
            no_good.append(key)
    print('每台可播线路：%d 台有可用源' % sum(1 for v in out['channels'].values() if v))
    if no_good:
        print('全灭（无可用源）：%s' % ', '.join(no_good))

    with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('已写入 %s（%d 字节）' % (args.out, os.path.getsize(args.out)))


if __name__ == '__main__':
    main()