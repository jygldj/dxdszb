# -*- coding: utf-8 -*-
"""
瓜子影视（Gz360 / 对齐 2026-12-13 新版 9527.jar 协议）本地 py 源 —— jiuyue / 模拟器副本专用
================================================================
站点：瓜子影视 APP（走 vd.wmvbo.com 的 HLS 直链）
接口：POST /App/... 加密协议
      * 请求体 AES-CBC 加密（每次随机 key/iv），key/iv 用 RSA 公钥包裹进 keys
      * 签名 = 排序后的 key=value + 固定盐 的 MD5（大写）
      * 响应 data.keys（RSA 私钥解出会话 key/iv）+ data.response_key（AES 解密）
      * header 参数已对齐新版 jar：code=GZ0001、packagename=com.m24f9a54a9...
      * 接口：Device/signUp|signIn、IndexList/indexList、Index/findMoreVod、
              IndexPlay/playInfo、Resource/Vurl/show、Resource/VurlDetail/showOne
维护约定（重要）：
  1) 播放直链带时间戳，约 10 分钟过期，过期即 403 —— 所以 playerContent 每次
     都实时调用 showOne 现取，绝不缓存播放地址（jar 版 csp_Gz360 就是拿到缓存
     的旧地址才 0KB/s，本 py 源就是为根治这个问题而写）。
  2) 服务器时间 = 本机时间 + 4 小时；新鲜度校验按服务器时间比对。
  3) 域名池 sdapi.m5rwgtj.com 打头（实测能出新鲜地址），逐个轮询兜底。
  4) 同源提示：本源与「瓜子 • 影视」(key 瓜子影视 / csp_Gz360 / ./9527.jar)
     同片库、同协议，只是两套取流通道；jar 那条保留作备份，不要删除。
  5) 兼容：py 环境需 pycryptodome（Crypto）；请求走 base.spider 的 self.post。
"""
import re
import sys
import json
import time
import base64
import hashlib
import hmac
import random
import string

from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Util.Padding import pad, unpad
from base.spider import Spider

sys.path.append('..')

MAGIC = "*&zvdvdvddbfikkkumtmdwqppp?|4Y!s!2br"
PUB = "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDUM5+/y8sPsWkd1/RQS64X259EUwxFXFE5HlA65MqrxnPs0JqoSRojSDy5QhwvROlaD6TwRQHKMY2OAZ6SnQeUJsChTEFIR9qUkwrs3/MVUMxjsv6JS6Oe/juclyJGTgVmDhB55EafXsD0SQYVj/QXXsxR6ewR5E2kL52yAAD4yQIDAQAB"
PRIV = """-----BEGIN PRIVATE KEY-----
MIICdgIBADANBgkqhkiG9w0BAQEFAASCAmAwggJcAgEAAoGAe6hKrWLi1zQmjTT1
ozbE4QdFeJGNxubxld6GrFGximxfMsMB6BpJhpcTouAqywAFppiKetUBBbXwYsYU
1wNr648XVmPmCMCy4rY8vdliFnbMUj086DU6Z+/oXBdWU3/b1G0DN3E9wULRSwc
KZT3wj/cCI1vsCm3gj2R5SqkA9Y0CAwEAAQKBgAJH+4CxV0/zBVcLiBCHvSANm0l7
HetybTh/j2p0Y1sTXro4ALwAaCTUeqdBjWiLSo9lNwDHFyq8zX90+gNxa7c5EqcW
V9FmlVXr8VhfBzcZo1nXeNdXFT7tQ2yah/odtdcx+vRMSGJd1t/5k5bDd9wAvYdI
DblMAg+wiKKZ5KcdAkEA1cCakEN4NexkF5tHPRrR6XOY/XHfkqXxEhMqmNbB9U34
saTJnLWIHC8IXys6Qmzz30TtzCjuOqKRRy+FMM4TdwJBAJQZFPjsGC+RqcG5UvVM
iMPhnwe/bXEehShK86yJK/g/UiKrO87h3aEu5gcJqBygTq3BBBoH2md3pr/W+hUM
WBsCQQChfhTIrdDinKi6lRxrdBnn0Ohjg2cwuqK5zzU9p/N+S9x7Ck8wUI53DKm8
jUJE8WAG7WLj/oCOWEh+ic6NIwTdAkEAj0X8nhx6AXsgCYRql1klbqtVmL8+95KZ
K7PnLWG/IfjQUy3pPGoSaZ7fdquG8bq8oyf5+dzjE/oTXcByS+6XRQJAP/5ciy1b
L3NhUhsaOVy55MHXnPjdcTX0FaLi+ybXZIfIQ2P4rb19mVq1feMbCXhz+L1rG8oa
t5lYKfpe8k83ZA==
-----END PRIVATE KEY-----"""
HDR = {
    "User-Agent": "okhttp/3.12.0",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "code": "GZ0001",
    "version": "2610029",
    "packagename": "com.m24f9a54a9.v8c33d44d0.p4f7c4343020261203",
    "ver": "3.0.6.4",
    "api-ver": "3.0.6.4",
}
PLAY_HEADER = json.dumps({"User-Agent": "Lavf/57.83.100", "Referer": "http://WJiZxLXA2.com/"})


class Spider(Spider):
    def getName(self):
        return "瓜子影视"

    def init(self, extend=''):
        self.hosts = [
            "https://sdapi.m5rwgtj.com",
            "https://sdapi.wjwyms.com",
        ]
        self.host_index = 0
        self.host = self.hosts[0]
        self.token = ""
        self._authed = False
        self._cache = {}
        self._auth()

    # ---------- 加密/签名工具 ----------
    def _rand16(self):
        return ''.join(random.choice(string.ascii_letters + string.digits) for _ in range(16))

    def _aes_enc(self, key, iv, data):
        c = AES.new(key.encode(), AES.MODE_CBC, iv.encode())
        return c.encrypt(pad(data, AES.block_size))

    def _aes_dec(self, key, iv, data):
        c = AES.new(key.encode(), AES.MODE_CBC, iv.encode())
        return unpad(c.decrypt(data), AES.block_size)

    def _rsa_enc(self, text):
        k = RSA.import_key("-----BEGIN PUBLIC KEY-----\n" + PUB + "\n-----END PUBLIC KEY-----")
        return base64.b64encode(PKCS1_v1_5.new(k).encrypt(text.encode())).decode()

    def _rsa_dec(self, b64):
        k = RSA.import_key(PRIV)
        return PKCS1_v1_5.new(k).decrypt(base64.b64decode(b64), None)

    def _jhash(self, s):
        h = 0
        for ch in s:
            h = (31 * h + ord(ch)) & 0xFFFFFFFF
        return h

    def _jb(self, i):
        i &= 0xFFFFFFFF
        return bytes([(i >> 24) & 255, (i >> 16) & 255, (i >> 8) & 255, i & 255])

    def _old_key(self):
        buf = self._jb(int(time.time())) + self._jb(random.randint(0, 2**31 - 1)) + bytes([3, 0]) + self._jb(self._jhash("1a2b3c4d5e6f7g8h"))
        sig = hmac.new(b"d6fc3a4a06adbde89223bvefedc24fecde188aaa9161", buf, hashlib.sha1).digest()
        return base64.b64encode(buf + self._jb(self._jhash(base64.b64encode(sig).decode()))).decode()

    # ---------- 认证 ----------
    def _auth(self):
        nk = hashlib.sha1(str(random.random()).encode()).hexdigest().upper()
        r = self._request("/App/Authentication/Device/signIn", {"new_key": nk, "old_key": self._old_key()}, is_auth=True)
        if (r.get('code') == 403) or not r.get('plain'):
            r = self._request("/App/Authentication/Device/signUp", {"new_key": nk, "old_key": self._old_key(), "recommend_id": ""}, is_auth=True)
        self.token = ((r.get('plain') or {}).get('token') or '')
        self._authed = bool(self.token)
        return self._authed

    def _ensure_auth(self):
        if not self._authed or not self.token:
            self._auth()

    # ---------- 核心请求 ----------
    def _request(self, path, body=None, is_auth=False):
        body = dict(body or {})
        if not is_auth:
            self._ensure_auth()
        key, iv = self._rand16(), self._rand16()
        plain = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        request_key = self._aes_enc(key, iv, plain).hex().upper()
        keys = self._rsa_enc(json.dumps({"key": key, "iv": iv}, separators=(",", ":")))
        ts = str(int(time.time()))
        params = {
            "token_id": "",
            "token": self.token,
            "phone_type": "1",
            "request_key": request_key,
            "app_id": "1",
            "time": ts,
            "keys": keys,
        }
        sign_src = ",".join("%s=%s" % (k, v) for k, v in params.items()) + MAGIC
        params["signature"] = hashlib.md5(sign_src.encode()).hexdigest().upper()
        params["phone_model"] = "xiaomi-22021211rc"
        params["ad_version"] = "1"
        params["lang"] = "zh_cn"
        hdr = dict(HDR)
        hdr["Referer"] = self.host
        try:
            resp = self.post(self.host + path, headers=hdr, data=params, timeout=12)
            j = resp.json()
        except Exception as e:
            return {"code": -1, "msg": repr(e)}
        if j.get('code') == 200 and isinstance(j.get('data'), dict):
            d = j['data']
            try:
                kv = json.loads(self._rsa_dec(d['keys']))
                inner = json.loads(self._aes_dec(kv['key'], kv['iv'], bytes.fromhex(d['response_key'])))
                j['plain'] = inner
            except Exception as e:
                j['plain'] = {}
        return j

    def _call(self, path, body, use_cache=True):
        ck = path + "_" + hashlib.md5(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if use_cache and ck in self._cache:
            return self._cache[ck]
        for attempt in range(2):
            for _ in range(len(self.hosts)):
                self.host = self.hosts[self.host_index]
                r = self._request(path, body)
                if r.get('code') == 200 and r.get('plain') is not None:
                    if use_cache:
                        self._cache[ck] = r['plain']
                    return r['plain']
                self.host_index = (self.host_index + 1) % len(self.hosts)
            # 一轮全失败：重新认证再试
            self._auth()
        return None

    # ---------- 新鲜度 ----------
    def _is_fresh(self, url):
        """直链时间戳与服务器时间(本机+4h)比对，超过 12 分钟视为旧地址。"""
        if not url:
            return False
        m = re.search(r'/(\d{14})/', url)
        if not m:
            return True  # 无时间戳不判断，交给播放器
        try:
            ts = time.mktime(time.strptime(m.group(1), '%Y%m%d%H%M%S'))
            return abs((time.time() + 4 * 3600) - ts) < 720
        except Exception:
            return True

    # ---------- 业务方法 ----------
    def homeContent(self, filter):
        classes = [
            {"type_name": "电影", "type_id": "1"},
            {"type_name": "电视剧", "type_id": "2"},
            {"type_name": "综艺", "type_id": "3"},
            {"type_name": "动漫", "type_id": "4"},
            {"type_name": "短剧", "type_id": "64"},
            {"type_name": "音乐", "type_id": "72"},
            {"type_name": "AI漫剧", "type_id": "74"},
        ]
        filters = {}
        for c in classes:
            tid = c['type_id']
            filters[tid] = [
                {"key": "sort", "name": "排序", "value": [
                    {"n": "最新", "v": "d_id"}, {"n": "最热", "v": "d_hits"}, {"n": "评分", "v": "d_score"},
                ]},
            ]
        return {"class": classes, "filters": filters}

    def homeVideoContent(self):
        return {'list': []}

    def categoryContent(self, tid, pg, filter, extend):
        videos = []
        body = {
            "tid": tid, "sub": "0", "area": extend.get('area', '0'),
            "year": extend.get('year', '0'), "page": str(pg),
            "sort": extend.get('sort', 'd_id'), "pageSize": "30",
        }
        data = self._call("/App/IndexList/indexList", body)
        for item in ((data or {}).get('list') or []):
            cont = str(item.get('vod_continu') or '0')
            remark = '电影' if cont in ('0', '') else ('更新至' + cont + '集' if cont.isdigit() else cont)
            videos.append({
                "vod_id": str(item.get('vod_id', '')),
                "vod_name": item.get('vod_name', ''),
                "vod_pic": item.get('vod_pic', ''),
                "vod_remarks": remark,
            })
        return {'list': videos, 'page': int(pg), 'pagecount': 9999, 'limit': 30, 'total': 999999}

    def detailContent(self, ids):
        vid = str(ids[0]).split('/')[0]
        info = self._call("/App/IndexPlay/playInfo", {
            "token_id": "", "vod_id": vid, "mobile_time": str(int(time.time() * 1000)),
            "token": self.token, "vurl_cloud_id": "2", "vod_d_id": vid,
        })
        vod = ((info or {}).get('vodInfo') or {})
        eps = ((self._call("/App/Resource/Vurl/show", {"vurl_cloud_id": "2", "vod_d_id": vid}) or {}).get('list') or [])

        froms, urls = [], []
        for res in ("1080", "720", "480"):
            segs = []
            for idx, item in enumerate(eps):
                pinfo = (item.get('play') or {}).get(res) or {}
                param = pinfo.get('param') or ''
                if not param or str(pinfo.get('show_type', '')) == '2':
                    continue
                kv = dict(x.split('=', 1) for x in param.split('&') if '=' in x)
                kv['vod_id'] = kv.get('vod_d_id', vid)
                enc = base64.urlsafe_b64encode(json.dumps(kv, separators=(',', ':')).encode()).decode()
                title = item.get('title') or ('第%d集' % (idx + 1))
                segs.append('%s$%s' % (title, enc))
            if segs:
                froms.append(res + 'P')
                urls.append('#'.join(segs))

        # 无线路兜底：给一个空播放源，避免播放器选中空线路时崩溃
        if not urls:
            froms, urls = ['线路'], ['暂无线路$']

        detail = {
            "vod_id": vid,
            "vod_name": vod.get('vod_name', ''),
            "vod_pic": vod.get('vod_pic', ''),
            "vod_year": str(vod.get('vod_year', ''))[:4],
            "vod_area": vod.get('vod_area', ''),
            "vod_actor": vod.get('vod_actor', ''),
            "vod_director": vod.get('vod_director', ''),
            "vod_content": str(vod.get('vod_use_content', '')).strip(),
            "vod_play_from": '$$$'.join(froms),
            "vod_play_url": '$$$'.join(urls),
        }
        return {'list': [detail]}

    def searchContent(self, key, quick, pg=1):
        videos = []
        data = self._call("/App/Index/findMoreVod", {"keywords": key, "order_val": "1", "page": str(pg)}, use_cache=False)
        for item in ((data or {}).get('list') or []):
            cont = str(item.get('vod_continu') or '0')
            remark = '电影' if cont in ('0', '') else ('更新至' + cont + '集' if cont.isdigit() else cont)
            videos.append({
                "vod_id": str(item.get('vod_id', '')),
                "vod_name": item.get('vod_name', ''),
                "vod_pic": item.get('vod_pic', ''),
                "vod_remarks": remark,
            })
        return {'list': videos, 'page': int(pg), 'pagecount': 9999, 'limit': 30, 'total': 999999}

    def playerContent(self, flag, id, vipFlags):
        """实时取流：每次现调 showOne 拿新鲜地址，绝不缓存（旧地址会 403）。"""
        try:
            kv = json.loads(base64.urlsafe_b64decode(id.encode()).decode())
        except Exception:
            return {"parse": 0, "url": ""}

        # 最多两轮（每轮遍历全部域名 + 重新认证）；取到新鲜地址才返回
        for attempt in range(2):
            for _ in range(len(self.hosts)):
                self.host = self.hosts[self.host_index]
                data = self._request("/App/Resource/VurlDetail/showOne", kv)
                plain = data.get('plain') or {}
                u = None
                pu = plain.get('playUrl')
                if isinstance(pu, dict):
                    u = pu.get('url')
                elif isinstance(pu, str):
                    u = pu
                elif isinstance(pu, list) and pu:
                    u = pu[0]
                if not u:
                    u = plain.get('url')
                if u and self._is_fresh(u):
                    # 对齐新版 jar：url 为数组 ["分辨率标记", m3u8]，TVBox 逐项尝试
                    return {"parse": 0, "playUrl": "", "url": ["1080", u], "header": PLAY_HEADER}
                self.host_index = (self.host_index + 1) % len(self.hosts)
            self._auth()
        # 兜底：返回最后一轮 URL（即便判旧，也交播放器试一次）
        return {"parse": 0, "url": ""}

    def isVideoFormat(self, url):
        return any(str(url).lower().endswith(x) for x in ('.m3u8', '.mp4', '.flv', '.ts'))

    def manualVideoCheck(self):
        pass

    def localProxy(self, params):
        return None

if __name__ == '__main__':
    sp = Spider()
    sp.init('')
    h = sp.homeContent(False)
    print('分类:', [c['type_id'] + ':' + c['type_name'] for c in h['class']])
    c = sp.categoryContent('1', '1', True, {})
    print('电影列表条数:', len(c['list']))
    if c['list']:
        vid = c['list'][0]['vod_id']
        d = sp.detailContent([vid])['list'][0]
        print('详情:', d['vod_name'], '| 线路:', d['vod_play_from'])
        if d['vod_play_url']:
            first_line = d['vod_play_url'].split('$$$')[0]
            first = first_line.split('#')[0]
            name, eid = first.split('$', 1)
            p = sp.playerContent(d['vod_play_from'].split('$$$')[0], eid, [])
            u = p['url'][-1] if isinstance(p['url'], list) else p['url']
            print('取流:', 'URL=' + u[:100], '| fresh=' + str(sp._is_fresh(u)))
