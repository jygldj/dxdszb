# -*- coding: utf-8 -*-
# 潮流影视（AppRJ = 热播 APP，后端 http://v.rbotv.cn）TVBox Python 源
#
# ══ 同源提示（用户 2026-12-13 指出，勿当成三条独立线路）══
#   api.json 里这三条其实是同一个后端 http://v.rbotv.cn（CatVodSpider 的 AppRJ 类）：
#     1) 🍿潮流ᵖʸ｜APP   → key py_潮流，api ./py/潮流.py（本文件）
#     2) 📱热播ᵖʸ｜APP   → key py_热播，api ./py/热播.py（@嗷呜 原版写法）
#     3) 🌞热播｜蓝光秒播  → key 热播影视，api csp_AppRJ（走 ./9527.jar 的 Java 实现）
#   同 host、同 sign 密钥（md5(固定密钥+时间戳)）、同 /v3 接口、同片库同线路，
#   所以同一部片子在三条里搜到的结果、可切的线路完全一致。
#   → 日常只看一条即可，其余留着当备份；某条失效时换另一条顶上。
#   → 改接口/改排序/修 bug 时三条要同步改，别只改一条。
#
# 接口行为（2026-12-13 实测，与公开的「热播APP.py」同源，本版按实测做了调整）：
#   - 所有接口都是 POST /v3/...，multipart 表单，固定带 sign + timestamp
#     sign = md5(固定密钥 + 秒级时间戳)，缺了只会返回空
#   - /v3/type/top_type   分类 + 每个分类的 类型/地区/语言/年代 筛选项
#   - /v3/type/tj_vod     首页推荐（cai + loop + type_vod）
#   - /v3/home/type_search 分类列表（type_id, limit, page, class/area/lang/year）
#   - /v3/home/vod_details 详情（含 vod_play_list：每线路 flag/name/referer/ua/parse_urls/urls）
#   - /v3/home/search     搜索（keyword, limit, page）
#   - 播放：多数线路 urls[].url 本身就是 m3u8 直链 → 直接返回，不再绕解析；
#     少数带前缀（如 "NBY-..."）才需要走 parse_urls 里的解析接口（localProxy 中转）
import hashlib
import json
import re
import sys
import time
from base64 import b64decode, b64encode

import requests

sys.path.append('..')
from base.spider import Spider


class Spider(Spider):

    def getName(self):
        return "潮流影视"

    def init(self, extend=""):
        self.host = "http://v.rbotv.cn"
        self.secret = "7gp0bnd2sr85ydii2j32pcypscoc4w6c7g5spl"
        self.headers = {
            "User-Agent": "okhttp-okgo/jeasonlzy",
            "Accept-Language": "zh-CN,zh;q=0.8",
        }
        self.limit = 12
        self.filters = {}

    # ---------- 基础 ----------
    def _sign_files(self, params=None):
        files = dict(params or {})
        ts = str(int(time.time()))
        sign = hashlib.md5((self.secret + ts).encode("utf-8")).hexdigest()
        files["sign"] = (None, sign)
        files["timestamp"] = (None, ts)
        files[""] = (None, "")
        return files

    def _post(self, path, params=None):
        files = self._sign_files(params)
        for _ in range(2):
            try:
                r = requests.post(self.host + path, headers=self.headers, files=files, timeout=15)
                data = r.json()
                if data.get("data") or data.get("code") == 1:
                    return data
            except Exception as e:
                print("post error", path, e)
                time.sleep(1)
        return {}

    def _cover(self, v):
        pic = v.get("vod_pic") or v.get("vod_pic_thumb") or ""
        return pic

    def _videos(self, data):
        out = []
        for v in data or []:
            vid = v.get("vod_id")
            if not vid or str(vid) == "0":
                continue
            out.append({
                "vod_id": str(vid),
                "vod_name": v.get("vod_name") or "",
                "vod_pic": self._cover(v),
                "vod_remarks": v.get("vod_remarks") or v.get("tag") or "",
            })
        return out

    def e64(self, text):
        try:
            return b64encode(text.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""

    def d64(self, text):
        try:
            return b64decode(text.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""

    # ---------- 首页 ----------
    def homeContent(self, filter):
        result = {"class": [], "filters": {}, "list": []}
        data = self._post("/v3/type/top_type")
        classes = []
        filters = {}
        for t in (data.get("data") or {}).get("list") or []:
            tid = t.get("type_id")
            if tid is None:
                continue
            classes.append({"type_id": str(tid), "type_name": t.get("type_name") or ""})
            fts = []
            for key in ("extend", "area", "lang", "year"):
                vals = t.get(key) or []
                vals = [x for x in vals if x and x != "全部"]
                if len(vals) >= 1:
                    fts.append({
                        "name": {"extend": "类型", "area": "地区", "lang": "语言", "year": "年代"}[key],
                        "key": key,
                        "value": [{"n": x, "v": x} for x in vals],
                    })
            if fts:
                filters[str(tid)] = fts
        self.filters = filters
        result["class"] = classes
        result["filters"] = filters
        result["list"] = self.homeVideoContent().get("list", [])
        return result

    def homeVideoContent(self):
        try:
            data = self._post("/v3/type/tj_vod")
            d = data.get("data") or {}
            items = (d.get("cai") or []) + (d.get("loop") or [])
            if not items:
                for v in d.get("type_vod") or []:
                    items.extend(v.get("list") or [])
            return {"list": self._videos(items)}
        except Exception as e:
            print("homeVideoContent error", e)
            return {"list": []}

    # ---------- 分类 ----------
    def categoryContent(self, tid, pg, filter, extend):
        result = {"list": [], "page": int(pg), "pagecount": 9999, "limit": self.limit, "total": 0}
        try:
            params = {
                "type_id": (None, str(tid)),
                "limit": (None, str(self.limit)),
                "page": (None, str(pg)),
            }
            if isinstance(extend, dict):
                for k, v in extend.items():
                    if not v:
                        continue
                    key = "class" if k in ("extend", "class") else k
                    params[key] = (None, str(v))
            data = self._post("/v3/home/type_search", params)
            d = data.get("data") or {}
            result["list"] = self._videos(d.get("list"))
            total = d.get("total") or 0
            if total:
                result["total"] = int(total)
                result["pagecount"] = max(1, (int(total) + self.limit - 1) // self.limit)
            else:
                result["pagecount"] = int(pg) + 1 if d.get("list") else int(pg)
        except Exception as e:
            print("categoryContent error", e)
        return result

    # ---------- 详情 ----------
    def detailContent(self, ids):
        result = {"list": []}
        try:
            vod_id = ids[0] if isinstance(ids, list) else ids
            data = self._post("/v3/home/vod_details", {"vod_id": (None, str(vod_id))})
            v = data.get("data") or {}
            if not v:
                return result
            content = v.get("vod_content") or ""
            content = re.sub(r"<[^>]+>", "", content) if content else ""
            vod = {
                "vod_id": str(vod_id),
                "vod_name": v.get("vod_name") or "",
                "vod_pic": self._cover(v),
                "type_name": v.get("type_name") or "",
                "vod_year": v.get("vod_year") or "",
                "vod_area": v.get("vod_area") or "",
                "vod_remarks": v.get("vod_remarks") or "",
                "vod_actor": v.get("vod_actor") or "",
                "vod_director": v.get("vod_director") or "",
                "vod_content": content,
            }
            froms, urls = [], []
            for i, pl in enumerate(v.get("vod_play_list") or []):
                items = pl.get("urls") or []
                if not items:
                    continue
                flag = pl.get("flag") or ""
                line_name = re.sub(r"[（(][^）)]*[)）]", "", pl.get("name") or "").strip()
                if line_name and flag:
                    label = f"{line_name}（{flag}）"
                else:
                    label = line_name or flag or ("线路" + str(i + 1))
                eps = []
                for j, u in enumerate(items):
                    payload = {
                        "url": u.get("url") or "",
                        "p": pl.get("parse_urls") or [],
                        "r": pl.get("referer") or "",
                        "u": pl.get("ua") or "",
                    }
                    ep_name = u.get("name") or str(j + 1)
                    eps.append(f"{ep_name}${self.e64(json.dumps(payload, ensure_ascii=False))}")
                froms.append(label)
                urls.append("#".join(eps))
            vod["vod_play_from"] = "$$$".join(froms)
            vod["vod_play_url"] = "$$$".join(urls)
            result["list"] = [vod]
        except Exception as e:
            print("detailContent error", e)
        return result

    # ---------- 搜索 ----------
    def searchContent(self, key, quick, pg="1"):
        result = {"list": [], "page": str(pg)}
        try:
            params = {
                "limit": (None, str(self.limit)),
                "page": (None, str(pg)),
                "keyword": (None, key),
            }
            data = self._post("/v3/home/search", params)
            result["list"] = self._videos((data.get("data") or {}).get("list"))
        except Exception as e:
            print("searchContent error", e)
        return result

    # ---------- 播放 ----------
    def playerContent(self, flag, id, vipFlags):
        try:
            info = json.loads(self.d64(id))
        except Exception:
            return {"parse": 1, "url": id, "header": self.headers}
        url = (info.get("url") or "").strip()
        header = {}
        if info.get("r"):
            header["Referer"] = info["r"]
        if info.get("u"):
            header["User-Agent"] = info["u"]
        if not header:
            header = dict(self.headers)

        # 直链（大多数云线路都属于这种）：直接交给播放器，最快
        low = url.lower()
        if url.startswith("http") and (".m3u8" in low or ".mp4" in low or ".flv" in low):
            return {"parse": 0, "url": url, "header": header}

        # 加密/特殊线路：走站点给的解析接口
        parsers = info.get("p") or []
        if parsers:
            try:
                proxy = self.getProxyUrl()
            except Exception:
                proxy = ""
            if proxy:
                proxy = proxy.rstrip("&")
                play = []
                for i, p in enumerate(parsers):
                    payload = {"url": url, "p": p, "r": info.get("r") or "", "u": info.get("u") or ""}
                    play.extend([f"解析{i + 1}", f"{proxy}&data={self.e64(json.dumps(payload, ensure_ascii=False))}"])
                return {"parse": 0, "url": play, "header": header}

        return {"parse": 1, "url": url, "header": header}

    def localProxy(self, param):
        try:
            info = json.loads(self.d64(param.get("data", "")))
            header = {}
            if info.get("r"):
                header["Referer"] = info["r"]
            if info.get("u"):
                header["User-Agent"] = info["u"]
            r = requests.get(f"{info.get('p')}{info.get('url')}", headers=header or self.headers, timeout=20)
            res = r.json()
            url = res.get("url") or (res.get("data") or {}).get("url") or ""
            if url:
                return [302, "video/MP2T", None, {"Location": url}]
            return [500, "text/plain", "no url".encode("utf-8")]
        except Exception as e:
            return [500, "text/plain", str(e).encode("utf-8")]

    def isVideoFormat(self, url):
        low = (url or "").lower()
        return ".m3u8" in low or ".mp4" in low or ".flv" in low

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    def liveContent(self, url):
        return None
