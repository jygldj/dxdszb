# -*- coding: utf-8 -*-
# 饭搭子影视（fdzys）TVBox Python 源
#
# 站点说明（2026-12-13 实测）：
#   - 站点用 mizhiady 模板，聚合多家云播（无印云/天堂云/优质云/如意云/红牛云/星河云/量子云/量子资源/无尽云/非凡云…），
#     每个影片的线路 sid 由后端按片分配，sid → 线路名的映射逐片不同，所以线路一律从详情页现抓，不要硬编码。
#   - 分类：/movie /tv /zongyi /dongman /duanju /tiyu，列表 /{cat}/all?page=N，排序 /{cat}/all/{hot|latest|score}?page=N。
#     注意：站点不支持地区/年份/类型与排序的组合筛选（all-dalu-2026 这类拼法返回空页），所以 filter 只做排序。
#   - 详情：/{cat}/{slug}，选集面板 id=playlistN 带 data-sid，选集链接形如 /{cat}/{slug}/{n}（部分分类已自带 ?sid=N）。
#   - 播放：选集页里 player_aaaa.url，多为直链 m3u8；也有 /share/<hash> 型的分享页（需再取 var main 拼 host）；
#     sid=1 常见 bilibili 第三方剧集页，交给 TVBox 嗅探即可。
#   - 搜索：/yu-{关键词}-xianguan-de-yingpian-shippin-zhibo（单页结果）。
#   - 备用域名：fdzys.com（同站）。
import json
import re
import sys
import time
import urllib.parse

import requests

sys.path.append('..')
from base.spider import Spider


class Spider(Spider):

    def getName(self):
        return "饭搭子影视"

    def init(self, extend=""):
        self.host = "https://fdzys.net"
        self.backup_host = "https://fdzys.com"
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
            "Referer": self.host + "/",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        self.categories = [
            {"type_id": "movie", "type_name": "电影"},
            {"type_id": "tv", "type_name": "电视剧"},
            {"type_id": "zongyi", "type_name": "综艺"},
            {"type_id": "dongman", "type_name": "动漫"},
            {"type_id": "duanju", "type_name": "短剧"},
            {"type_id": "tiyu", "type_name": "体育"},
        ]
        sort_filter = [{
            "key": "sort",
            "name": "排序",
            "value": [
                {"n": "默认", "v": ""},
                {"n": "最热", "v": "hot"},
                {"n": "最新", "v": "latest"},
                {"n": "好评", "v": "score"},
            ],
        }]
        self.filters = {}
        for c in self.categories:
            self.filters[c["type_id"]] = sort_filter

    # ---------- 基础工具 ----------
    def _get(self, url, referer=None):
        headers = dict(self.headers)
        if referer:
            headers["Referer"] = referer
        headers["Referer"] = headers.get("Referer") or self.host + "/"
        for host in [self.host, self.backup_host]:
            u = url.replace(self.host, host).replace(self.backup_host, host)
            try:
                r = requests.get(u, headers=headers, timeout=12)
                r.encoding = "utf-8"
                if r.status_code == 200 and len(r.text) > 1000:
                    if host != self.host:
                        self.host = host
                        self.headers["Referer"] = host + "/"
                    return r.text
            except Exception:
                continue
        return ""

    def _abs(self, url, host=None):
        if not url:
            return ""
        url = url.strip()
        if url.startswith("//"):
            return "https:" + url
        if url.startswith("/"):
            return (host or self.host) + url
        return url

    def _clean(self, text):
        if not text:
            return ""
        text = re.sub(r"<[^>]+>", "", text)
        return re.sub(r"\s+", " ", text).strip()

    # ---------- 列表解析 ----------
    def _parse_list(self, html):
        videos = []
        if not html:
            return videos
        for block in html.split('<div class="myui-vodbox-content">')[1:]:
            m = re.search(r'<a href="(https?://[^"]+/(?:movie|tv|zongyi|dongman|duanju|tiyu)/[^"]+)"', block)
            if not m:
                continue
            link = self._abs(m.group(1))
            pic = re.search(r'data-src="([^"]+)"', block)
            name = re.search(r'alt="([^"]*)"', block)
            if not name or not name.group(1).strip():
                name = re.search(r'class="title">([^<]+)<', block)
            year = re.search(r'class="right">\s*(\d{4})\s*<', block)
            if not year:
                year = re.search(r'(\d{4})年\d{1,2}月\d{1,2}日', block) or re.search(r'(\d{4})年', block)
            videos.append({
                "vod_id": link,
                "vod_name": self._clean(name.group(1)) if name else "",
                "vod_pic": self._abs(pic.group(1)) if pic else "",
                "vod_remarks": (year.group(1) + "年") if year else "",
            })
        return videos

    def _pagecount(self, html, pg):
        pages = [int(x) for x in re.findall(r'[?&]page=(\d+)', html or "")]
        return max(pages) if pages else int(pg)

    # ---------- 首页 ----------
    def homeContent(self, filter):
        result = {"class": self.categories, "filters": self.filters, "list": []}
        try:
            result["list"] = self._parse_list(self._get(self.host + "/movie/all"))
        except Exception as e:
            print("homeContent error:", e)
        return result

    def homeVideoContent(self):
        try:
            return {"list": self._parse_list(self._get(self.host + "/movie/all"))}
        except Exception as e:
            print("homeVideoContent error:", e)
            return {"list": []}

    # ---------- 分类 ----------
    def categoryContent(self, tid, pg, filter, extend):
        result = {"list": [], "page": int(pg), "pagecount": 1, "limit": 24, "total": 0}
        try:
            sort = ""
            if isinstance(extend, dict):
                sort = (extend.get("sort") or "").strip()
            sort = sort if sort in ("hot", "latest", "score") else ""
            url = f"{self.host}/{tid}/all" + (f"/{sort}" if sort else "") + f"?page={pg}"
            html = self._get(url)
            videos = self._parse_list(html)
            result["list"] = videos
            result["pagecount"] = self._pagecount(html, pg)
            result["total"] = result["pagecount"] * 24
        except Exception as e:
            print("categoryContent error:", e)
        return result

    # ---------- 详情 ----------
    def detailContent(self, ids):
        result = {"list": []}
        try:
            url = ids[0] if isinstance(ids, list) else ids
            url = self._abs(url)
            html = self._get(url)
            if not html:
                return result

            # 标题：电视剧/短剧模板是 h1.title，电影模板是 h1.title_name（内含 <span class="title_ep">正片</span>）
            name = re.search(r'<h1 class="(?:title_name|title)"[^>]*>(.*?)</h1>', html, re.S)
            name_text = ""
            if name:
                name_text = self._clean(re.sub(r'<span class="title_ep">.*?</span>', '', name.group(1)))
            if not name_text:
                og = re.search(r'property="og:title" content="([^"]*)"', html)
                if og:
                    name_text = self._clean(og.group(1).split('_')[0])

            # 封面：og:image 两套模板都有，作为首选
            pic = re.search(r'property="og:image" content="([^"]+)"', html)
            if not pic:
                pic = re.search(r'<img class="lazyload"[^>]*data-original="([^"]+)"', html)

            # 简介：电视剧模板 intro 里是 <div>，电影模板里是 <p>
            intro_text = ""
            ipos = html.find('<div class="intro">')
            if ipos > 0:
                iseg = html[ipos:ipos + 8000]
                paras = re.findall(r'<p>(.*?)</p>', iseg, re.S)
                if paras:
                    intro_text = self._clean(" ".join(paras))
                else:
                    idiv = re.search(r'<div>([^<]{2,})</div>', iseg)
                    if idiv:
                        intro_text = self._clean(idiv.group(1))
                intro_text = re.sub(r'^简介[:：]\s*', '', intro_text)
                if intro_text in ("暂无", "暂无简介", "暂无介绍"):
                    intro_text = ""

            director = re.search(r'class="name">导演:</div>\s*([^<]*)', html) or re.search(
                r'class="detail-meta"[^>]*>导演[:：]\s*([^<]*)<', html)
            actor = re.search(r'class="name">主演:</div>\s*([^<]*)', html) or re.search(
                r'class="detail-meta"[^>]*>主演[:：]\s*([^<]*)<', html)
            tags = [self._clean(t) for t in re.findall(r'<a class="tag"[^>]*>([^<]+)</a>', html)]
            lang = re.search(r'class="item-top" title="([^"]*)"[^>]*>[^<]*</div>\s*<div class="item-bottom">语言', html)
            year = None
            for t in tags:
                if re.match(r'^\d{4}年?$', t):
                    year = re.match(r'^(\d{4})', t)
                    break
            if not year:
                year = re.search(r'(\d{4})年\d{1,2}月', html)

            # 线路名：<li class="swiper-slide player_name..." data-sid="N"><a ...>线路名<span ...>
            line_map = {}
            for sid, line_name in re.findall(
                    r'<li class="swiper-slide player_name[^"]*" data-sid="(\d+)"><a href="#playlist\d+"[^>]*class="swiper-slide-text">\s*([^<]+?)\s*<',
                    html):
                line_map[sid] = self._clean(line_name)

            # 选集面板：<div id="playlistN" ... data-sid="N"> ... <div class="listitem"><a href="/...">集名</a>
            # 注：部分详情页（如电影）PC / 移动各渲染一套完全相同的面板，按 (sid + 集链接) 去重
            panels = []
            seen = set()
            marks = [(m.start(), m.group(2)) for m in re.finditer(r'<div id="playlist(\d+)"[^>]*data-sid="(\d+)"', html)]
            for i, (pos, sid) in enumerate(marks):
                end = marks[i + 1][0] if i + 1 < len(marks) else len(html)
                seg = html[pos:end]
                eps = re.findall(r'<div class="listitem[^"]*"><a href="([^"]+)">([^<]*)</a>', seg)
                if not eps:
                    continue
                dedup_key = (sid, tuple(href for href, _ in eps))
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                panels.append({"sid": sid, "name": line_map.get(sid, ""), "eps": eps})

            # 线路排序：站点原顺序保留，但「天堂云」实测卡顿严重，一律排到最后（用户 2026-12-13 要求）
            panels.sort(key=lambda p: 1 if "\u5929\u5802" in (p["name"] or "") else 0)

            play_from, play_url = [], []
            used = {}
            for p in panels:
                line_name = p["name"] or ("线路" + p["sid"])
                used[line_name] = used.get(line_name, 0) + 1
                if used[line_name] > 1:
                    line_name = f"{line_name}{used[line_name]}"
                items = []
                for idx, (href, ep_name) in enumerate(p["eps"]):
                    ep_name = self._clean(ep_name) or str(idx + 1)
                    link = self._abs(href)
                    if "sid=" not in link:
                        link += ("&" if "?" in link else "?") + "sid=" + p["sid"]
                    items.append(f"{ep_name}${link}")
                play_from.append(line_name)
                play_url.append("#".join(items))

            vod = {
                "vod_id": url,
                "vod_name": name_text,
                "vod_pic": self._abs(pic.group(1)) if pic else "",
                "vod_year": year.group(1) if year else "",
                "vod_area": "",
                "vod_lang": lang.group(1) if lang else "",
                "vod_remarks": lang.group(1) if lang else "",
                "vod_director": self._clean(director.group(1)) if director else "",
                "vod_actor": self._clean(actor.group(1)) if actor else "",
                "vod_content": intro_text,
                "vod_play_from": "$$$".join(play_from),
                "vod_play_url": "$$$".join(play_url),
            }
            if tags:
                vod["vod_remarks"] = "·".join(tags[:2]) + (" · " + vod["vod_remarks"] if vod["vod_remarks"] else "")
            result["list"] = [vod]
        except Exception as e:
            print("detailContent error:", e)
        return result

    # ---------- 搜索 ----------
    def searchContent(self, key, quick, pg="1"):
        result = {"list": [], "page": int(pg)}
        try:
            try:
                pg = int(pg)
            except Exception:
                pg = 1
            if pg > 1:
                return result
            kw = urllib.parse.quote(key)
            url = f"{self.host}/yu-{kw}-xianguan-de-yingpian-shippin-zhibo"
            result["list"] = self._parse_list(self._get(url, referer=self.host + "/search"))
        except Exception as e:
            print("searchContent error:", e)
        return result

    # ---------- 播放 ----------
    def playerContent(self, flag, id, vipFlags):
        result = {"parse": 1, "url": id, "header": self.headers}
        try:
            play_url = self._abs(id)
            html = self._get(play_url, referer=self.host + "/")
            m = re.search(r"player_aaaa\s*=\s*(\{.*?\})\s*</script>", html, re.S)
            if not m:
                return result
            try:
                data = json.loads(m.group(1))
            except Exception:
                return result
            url = (data.get("url") or "").strip()
            if not url:
                return result
            if url.startswith("//"):
                url = "https:" + url

            if ".m3u8" in url or url.endswith(".mp4"):
                result = {"parse": 0, "url": url, "header": self.headers}
            elif "/share/" in url:
                share = self._get(url, referer=play_url)
                sm = re.search(r'var\s+main\s*=\s*"([^"]+)"', share)
                if sm:
                    path = sm.group(1).replace("\\/", "/")
                    if not path.startswith("http"):
                        host = re.match(r"(https?://[^/]+)", url)
                        path = (host.group(1) if host else "") + path
                    result = {"parse": 0, "url": path, "header": self.headers}
                elif "okzybo" in share or "redirecturl" in share:
                    # 部分分享页已换成跳转页，交给 TVBox 嗅探
                    result = {"parse": 1, "url": url, "header": self.headers}
            else:
                # 第三方剧集页（如 bilibili），交给 TVBox 嗅探
                result = {"parse": 1, "url": url, "header": self.headers}
        except Exception as e:
            print("playerContent error:", e)
        return result

    def isVideoFormat(self, url):
        return ".m3u8" in (url or "") or ".mp4" in (url or "")

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    def localProxy(self, param):
        return None

    def liveContent(self, url):
        return None