# -*- coding: utf-8 -*-
# 小苹果（LiteApple）新协议源 - 2026-12-11 重写
# 后端: http://asp.xpgtv.com  (v2.vod / v3.vod 新协议)
# 播放: http://c.xpgtv.net/m3u8/{加密串}.m3u8
import json
import requests
from base.spider import Spider

class Spider(Spider):
    def __init__(self):
        self.host = "http://asp.xpgtv.com"
        self.play_host = "http://c.xpgtv.net"
        self.headers = {
            "User-Agent": "okhttp/3.12.11",
            "Accept-Encoding": "gzip",
        }
        try:
            import urllib3
            urllib3.disable_warnings()
        except Exception:
            pass

    def getName(self):
        return "小苹果"

    def init(self, extend=""):
        pass

    def _get(self, path, params=None):
        try:
            r = requests.get(self.host + path, params=params, headers=self.headers, timeout=15, verify=False)
            if r.status_code == 200:
                return r.json()
        except Exception as e:
            print("请求失败 %s: %s" % (path, e))
        return None

    def homeContent(self, filter):
        result = {"class": [], "filters": {}, "list": [], "parse": 0, "jx": 0}
        data = self._get("/api.php/v2.vod/androidtypes")
        if not data or "data" not in data:
            return result
        classes, filters = [], {}
        for item in data.get("data", []):
            tid = item.get("type_id", "")
            tname = item.get("type_name", "")
            if tid == "" and tname == "":
                continue
            tid = str(tid)
            classes.append({"type_id": tid, "type_name": tname})
            fi = []
            fi.append({"key": "class", "name": "类型", "value": [{"n": "全部", "v": ""}] + [{"n": c, "v": c} for c in item.get("classes", []) if c]})
            fi.append({"key": "area", "name": "地区", "value": [{"n": "全部", "v": ""}] + [{"n": a, "v": a} for a in item.get("areas", []) if a]})
            fi.append({"key": "year", "name": "年份", "value": [{"n": "全部", "v": ""}] + [{"n": y, "v": y} for y in item.get("years", []) if y]})
            fi.append({"key": "sortby", "name": "排序", "value": [{"n": "时间", "v": "updatetime"}, {"n": "人气", "v": "hits"}, {"n": "评分", "v": "score"}]})
            filters[tid] = fi
        result["class"] = classes
        result["filters"] = filters
        home = self._get("/api.php/v2.main/androidhome")
        if home and "data" in home:
            dd = home["data"]
            vods = []
            top = dd.get("top")
            if isinstance(top, dict):
                vods.append(self._vod(top))
            for grp in dd.get("list", []):
                if isinstance(grp, dict):
                    for v in grp.get("list", []):
                        vods.append(self._vod(v))
            result["list"] = vods
        return result

    def homeVideoContent(self):
        home = self._get("/api.php/v2.main/androidhome")
        vods = []
        if home and "data" in home:
            dd = home["data"]
            top = dd.get("top")
            if isinstance(top, dict):
                vods.append(self._vod(top))
            for grp in dd.get("list", []):
                if isinstance(grp, dict):
                    for v in grp.get("list", []):
                        vods.append(self._vod(v))
        return {"list": vods}

    def categoryContent(self, tid, pg, filter, extend):
        extend = extend or {}
        params = {"page": str(pg), "type": str(tid)}
        for k_src, k_api in [("class", "class"), ("area", "area"), ("year", "year"), ("sortby", "sortby")]:
            v = extend.get(k_src, "")
            if v:
                params[k_api] = v
        result = {"list": [], "page": int(pg), "pagecount": 9999, "limit": 90, "total": 999999}
        data = self._get("/api.php/v2.vod/androidfilter10086", params)
        if data and "data" in data:
            result["list"] = [self._vod(x) for x in data["data"]]
        return result

    def detailContent(self, ids):
        vid = ids[0] if ids else ""
        result = {"list": []}
        # 甲案：改走 v3.vod/androiddetail —— 该端点返回的是「完整播放地址」
        # （形如 http://<CDN>/m3u8/<密文令牌>.m3u8），无需再自行拼主机；
        # 原 v3.vod/androiddetail2 只给裸密文，被脚本自拼到 c.xpgtv.net，
        # 服务端恒定回赠 195.5 秒宣传片（已实证）。
        data = self._get("/api.php/v3.vod/androiddetail", {"vod_id": str(vid)})
        if not data or data.get("code") != 200 or not isinstance(data.get("data"), dict):
            return result
        d = data["data"]
        play_url = []
        for u in d.get("urls", []):
            key = str(u.get("key") or u.get("name") or "播放").strip()
            url = str(u.get("url") or "").strip()
            if not url:
                continue
            play_url.append("%s$%s" % (key, url))
        vod = {
            "vod_id": str(d.get("id", vid)),
            "vod_name": d.get("name", ""),
            "vod_pic": d.get("pic", ""),
            "vod_year": d.get("year", ""),
            "vod_area": d.get("area", ""),
            "vod_actor": d.get("actor", "") or "",
            "vod_director": d.get("director", "") or "",
            "vod_content": d.get("content", "") or "",
            "type_name": d.get("className", ""),
            "vod_play_from": "小苹果",
            "vod_play_url": "#".join(play_url),
        }
        result["list"] = [vod]
        return result

    def searchContent(self, key, quick, pg="1"):
        result = {"list": [], "page": int(pg) if str(pg).isdigit() else 1}
        data = self._get("/api.php/v2.vod/androidsearch10086", {"page": str(pg), "wd": key})
        if data and "data" in data:
            result["list"] = [self._vod(x) for x in data["data"]]
        return result

    def playerContent(self, flag, id, vipFlags):
        # 甲案：detail 已给出完整播放地址（http 开头），原样透传，不再自造主机。
        # 仅当上游给出非 http 的裸串时，才退回旧的拼串兜底。
        url = id
        if not url.lower().startswith("http"):
            url = "%s/m3u8/%s.m3u8" % (self.play_host, url)
        return {"jx": 0, "parse": 0, "url": url, "header": json.dumps(self.headers)}

    def localProxy(self, param):
        return None

    def _vod(self, x):
        if not isinstance(x, dict):
            return {}
        return {
            "vod_id": str(x.get("id", "")),
            "vod_name": x.get("name", ""),
            "vod_pic": x.get("pic", ""),
            "vod_remarks": ("更新至%s" % x.get("updateInfo")) if x.get("updateInfo") else (x.get("score", "") or ""),
            "vod_year": x.get("year", ""),
            "vod_content": x.get("content", "") or "",
        }
