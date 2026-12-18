# -*- coding: utf-8 -*-
"""🍎小苹果ᵖʸ｜APP（小苹果 AppDrama 点播源 · TVBox py 版）

2026-12-17 全量重写：对齐 jar 版「苹果 • APP」（csp_AppDrama）行为
==================================================================
接口族：全部走**加密 protobuf**（http://122.228.193.199:30399），与 jar 版同源。

  GET  /api/v3/drama/getCategory?orderBy=type_id   → 11 个栏目 + 每栏目的筛选条件(converUrl)
  POST /api/proto/v5/drama/category                → 栏目下的节目列表（分页）
  POST /api/proto/v5/drama/getDetail               → 某节目的「集 × 线路」矩阵
  POST /api/proto/v5/videoUsableUrl                → 线路代号 → 真实播放地址

为什么改：原 py 版走明文接口 asp.xpgtv.com，只能出列表，播放恒为 195.5 秒宣传片；
且明文接口的栏目只有 5 个、每集只有 1 条线路、集数不全。

三个关键规则（逆向自 9527.jar 混淆 smali，2026-12-17 实测对拍）
----------------------------------------------------------
1. `vodPlayFrom` 必须等于播放路径自己的前缀，否则服务端**原样回显 path**（不换签）：
       path = "Ksvideo-aed4..."  → vodPlayFrom = "Ksvideo"
       path = "v035aag10002..."  → vodPlayFrom = 该线路的 source（bytedance / qq / fym3u8 …）
       path 以 http 开头          → 本身就是完整地址，不用换签
2. getDetail 返回的 videos 是「集 × 线路」矩阵：同一集会有 5~8 条线路
   （Ksvideo / bytedance / Dong / RRSP / bfzym3u8 / fym3u8 / zijianm3u8 / qq / qiyi / bilibili …），
   必须按集序号(字段2)分组后再按线路名(字段11=sourceCn)分组，才是「多线路」。
3. 换签返回的地址路径可能含中文（如 `第01集`），需做 URL 百分号编码后才能取流；
   快手线路分片带 `?pkey=` 查询串，拼接相对分片时必须保留完整 query。

实测（2026-12-17 20:45）：11 栏目全部可列出；「花朵盛开」59 集 × 7 线路，
第 01 集 7 条线路全部换签成功并出流（Ksvideo/bytedance/Dong/RRSP/bfzym3u8/fym3u8/zijianm3u8）。
"""
import json
import time
import base64
import random
import collections
import urllib.parse

try:
    import requests
    from urllib3 import disable_warnings
    disable_warnings()
except ImportError:
    requests = None

try:
    from base.spider import Spider
except Exception:
    Spider = object

# ---------- 加密接口 ----------
PROTO_HOST = 'http://122.228.193.199:30399'
# 站方配置（与 jar 版一致用本地 ./js/app_xpg_android.txt，内容即下面的 domain）
PROTO_SITE = './js/app_xpg_android.txt'

FIXED_KEY = 'ed5fdsgucxumegqa'          # dex 常量：AES-CBC 密钥/IV（publicParams 封装）
UA = 'okhttp/3.12.1'
CHARS = '1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'

DEFAULT_EXT = {
    "appName": "小苹果",
    "publicKey": ("MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCduNEnfxGaLuQRk5ABzXHhPV43zi00sCHjLo8BYc+Wi6"
                  "xXm2b4v0i28Sq4WlNCKhseft9fz8kO/qLr6/022o1RcuOU7e4GFL3U9WnNODwRBYSYWd+K8nqpI/tAUDmZ"
                  "EBGRWqjrc7x6aMl3A+xpnWkLbPCLsuhbuuUE3tv09oeOpwIDAQAB"),
    "dataKey": "S0VNDTJHOFHHCNMRAW5IV2TOS2PBPQ==",
    "dataIv": "OC1A06E197EF10CF3F6058CA7A803B5E",
    "pkg": "com.juechufsh.android.xpg1",
    "version": "1.0.0.3",
    "site": PROTO_SITE,
}

CAT_CACHE = {'t': 0, 'list': [], 'filters': {}}
CAT_TTL = 1800
APP_CFG = {'t': 0, 'map': {}}
APP_CFG_TTL = 1800


# ================= 纯 Python AES/RSA 降级实现 =================
def _pkcs7_pad(d):
    n = 16 - len(d) % 16
    return d + bytes([n]) * n


class _PureAES(object):
    """AES-ECB/CBC 最小实现（宿主无 cryptography/pycryptodome 时的兜底）。

    状态约定：列主序 state[r][c] = block[r + 4*c]；
    轮密钥映射：state[r][c] ^= w[round*4 + c][r]（FIPS-197 附录 B）。
    已用 FIPS-197 官方向量 + 与 pycryptodome 多块对拍验证。
    """

    def __init__(self, key):
        self._nk = len(key) // 4
        self._nr = self._nk + 6
        self._key = key

    @staticmethod
    def _xtime(a):
        a <<= 1
        if a & 0x100:
            a = (a ^ 0x11B) & 0xFF
        return a

    @staticmethod
    def _gmul(a, b):
        r = 0
        while b:
            if b & 1:
                r ^= a
            a = _PureAES._xtime(a)
            b >>= 1
        return r

    @staticmethod
    def _make_sbox():
        p = q = 1
        sbox = [0] * 256
        while True:
            p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
            q ^= q << 1
            q ^= q << 2
            q ^= q << 4
            q &= 0xFF
            if q & 0x80:
                q ^= 0x09
            x = q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) ^ ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4))
            sbox[p] = (x ^ 0x63) & 0xFF
            if p == 1:
                break
        sbox[0] = 0x63
        return sbox

    def _expand(self):
        nk, nr = self._nk, self._nr
        sbox = self._make_sbox()
        w = [list(self._key[i * 4:i * 4 + 4]) for i in range(nk)]
        rcon = 1
        for i in range(nk, 4 * (nr + 1)):
            t = list(w[i - 1])
            if i % nk == 0:
                t = t[1:] + t[:1]
                t = [sbox[x] for x in t]
                t[0] ^= rcon
                rcon = self._xtime(rcon)
            elif nk > 6 and i % nk == 4:
                t = [sbox[x] for x in t]
            w.append([w[i - nk][j] ^ t[j] for j in range(4)])
        return w

    def encrypt_block(self, block):
        w = self._expand()
        nr = self._nr
        sbox = self._make_sbox()
        s = [[block[r + 4 * c] for c in range(4)] for r in range(4)]

        def add_round_key(rnd):
            base = rnd * 4
            for r in range(4):
                for c in range(4):
                    s[r][c] ^= w[base + c][r]

        def shift_rows():
            for r in range(1, 4):
                s[r] = s[r][r:] + s[r][:r]

        def mix_columns():
            for c in range(4):
                a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
                s[0][c] = self._gmul(a0, 2) ^ self._gmul(a1, 3) ^ a2 ^ a3
                s[1][c] = a0 ^ self._gmul(a1, 2) ^ self._gmul(a2, 3) ^ a3
                s[2][c] = a0 ^ a1 ^ self._gmul(a2, 2) ^ self._gmul(a3, 3)
                s[3][c] = self._gmul(a0, 3) ^ a1 ^ a2 ^ self._gmul(a2, 2)

        add_round_key(0)
        for rnd in range(1, nr):
            for r in range(4):
                for c in range(4):
                    s[r][c] = sbox[s[r][c]]
            shift_rows()
            mix_columns()
            add_round_key(rnd)
        for r in range(4):
            for c in range(4):
                s[r][c] = sbox[s[r][c]]
        shift_rows()
        add_round_key(nr)
        return bytes(s[r][c] for c in range(4) for r in range(4))

    def encrypt_ecb(self, data):
        data = _pkcs7_pad(data)
        out = b''
        for i in range(0, len(data), 16):
            out += self.encrypt_block(data[i:i + 16])
        return out

    def encrypt_cbc(self, data, iv):
        data = _pkcs7_pad(data)
        out = b''
        prev = iv
        for i in range(0, len(data), 16):
            blk = bytes(x ^ y for x, y in zip(data[i:i + 16], prev))
            prev = self.encrypt_block(blk)
            out += prev
        return out


def _asn1_pub(b64spki):
    """解析 RSA SPKI DER -> (n, e)，纯 python（所有偏移均为相对当前缓冲区）。"""
    raw = base64.b64decode(b64spki)

    def rd(buf, o):
        tag = buf[o]
        o += 1
        ln = buf[o]
        o += 1
        if ln & 0x80:
            n = ln & 0x7f
            ln = int.from_bytes(buf[o:o + n], 'big')
            o += n
        return tag, buf[o:o + ln], o, o + ln

    _, seq, _, _ = rd(raw, 0)
    _, _, _, algo_end = rd(seq, 0)
    _, bs, _, _ = rd(seq, algo_end)
    off = 1 if bs and bs[0] == 0 else 0
    _, pk, _, _ = rd(bs, off)
    _, n, _, n_end = rd(pk, 0)
    _, e, _, _ = rd(pk, n_end)
    while n and n[0] == 0:
        n = n[1:]
    while e and e[0] == 0:
        e = e[1:]
    return int.from_bytes(n, 'big'), int.from_bytes(e, 'big')


def _rsa_pkcs1_pub(text, pubkey_b64):
    n, e = _asn1_pub(pubkey_b64)
    k = (n.bit_length() + 7) // 8
    m = text.encode()
    ps_len = k - 3 - len(m)
    alpha = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    ps = bytes(ord(random.choice(alpha)) for _ in range(ps_len))
    em = b'\x00\x02' + ps + b'\x00' + m
    c = pow(int.from_bytes(em, 'big'), e, n)
    return base64.b64encode(c.to_bytes(k, 'big')).decode()


def _aes_ecb_b64(text, key):
    """AES/ECB/PKCS7 + Base64。优先 Crypto，降级 cryptography，最后 _PureAES。"""
    try:
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import pad
        c = AES.new(key.encode(), AES.MODE_ECB)
        return base64.b64encode(c.encrypt(pad(text.encode(), 16))).decode()
    except ImportError:
        pass
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.padding import PKCS7
        p = PKCS7(128).padder()
        d = p.update(text.encode()) + p.finalize()
        e = Cipher(algorithms.AES(key.encode()), modes.ECB()).encryptor()
        return base64.b64encode(e.update(d) + e.finalize()).decode()
    except ImportError:
        return base64.b64encode(_PureAES(key.encode()).encrypt_ecb(text.encode())).decode()


def _aes_cbc_hex(text, key, iv):
    """AES/CBC/PKCS7 + 小写 hex。优先 Crypto，降级 cryptography，最后 _PureAES。"""
    try:
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import pad
        c = AES.new(key.encode(), AES.MODE_CBC, iv.encode())
        return c.encrypt(pad(text.encode(), 16)).hex()
    except ImportError:
        pass
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.padding import PKCS7
        p = PKCS7(128).padder()
        d = p.update(text.encode()) + p.finalize()
        e = Cipher(algorithms.AES(key.encode()), modes.CBC(iv.encode())).encryptor()
        return ''.join('%02x' % b for b in (e.update(d) + e.finalize()))
    except ImportError:
        return ''.join('%02x' % b for b in _PureAES(key.encode()).encrypt_cbc(text.encode(), iv.encode()))


def _rsa_b64(text, pubkey_b64):
    """RSA/ECB/PKCS1 加密（公钥）+ Base64。优先 Crypto，降级 cryptography，最后纯 python。"""
    try:
        from Crypto.Cipher import PKCS1_v1_5
        from Crypto.PublicKey import RSA
        k = RSA.import_key(base64.b64decode(pubkey_b64))
        return base64.b64encode(PKCS1_v1_5.new(k).encrypt(text.encode())).decode()
    except ImportError:
        pass
    try:
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives.serialization import load_der_public_key
        pub = load_der_public_key(base64.b64decode(pubkey_b64))
        return base64.b64encode(pub.encrypt(text.encode(), padding.PKCS1v15())).decode()
    except ImportError:
        return _rsa_pkcs1_pub(text, pubkey_b64)


# ================= protobuf 变长编码 =================
def _varint(v):
    out = b''
    while True:
        b = v & 0x7f
        v >>= 7
        out += bytes([b | (0x80 if v else 0)])
        if not v:
            return out


def _pstr(n, s):
    b = s.encode() if isinstance(s, str) else s
    return _varint((n << 3) | 2) + _varint(len(b)) + b


def _pint(n, v):
    return _varint((n << 3) | 0) + _varint(v)


def _pparse(b):
    out = {}
    o = 0

    def gv(o):
        v = 0
        s = 0
        while True:
            x = b[o]
            o += 1
            v |= (x & 0x7f) << s
            if not x & 0x80:
                return v, o
            s += 7

    while o < len(b):
        tag, o = gv(o)
        fn, wt = tag >> 3, tag & 7
        if wt == 0:
            v, o = gv(o)
            out.setdefault(fn, []).append(v)
        elif wt == 2:
            ln, o = gv(o)
            out.setdefault(fn, []).append(b[o:o + ln])
            o += ln
        elif wt == 5:
            out.setdefault(fn, []).append(b[o:o + 4])
            o += 4
        elif wt == 1:
            out.setdefault(fn, []).append(b[o:o + 8])
            o += 8
        else:
            break
    return out


def _rnd(n):
    return ''.join(random.choice(CHARS) for _ in range(n))


def _dec(v):
    """protobuf 字段值 → str（bytes 走 utf-8，失败回退 hex）"""
    if isinstance(v, bytes):
        try:
            return v.decode('utf-8')
        except Exception:
            return v[:40].hex()
    return str(v)


class Spider(Spider):
    def getName(self):
        return "小苹果"

    def init(self, extend=""):
        self.cfg = dict(DEFAULT_EXT)
        if isinstance(extend, dict):
            self.cfg.update(extend)
        elif isinstance(extend, str) and extend.strip().startswith('{'):
            try:
                self.cfg.update(json.loads(extend))
            except Exception:
                pass

        self.host = PROTO_HOST
        # 站方配置里带最新 domain（站点换网关也能跟上）。
        # 与 jar 版一致用本地 ./js/app_xpg_android.txt；py 运行时工作目录不确定，
        # 本地相对路径直接用内置 PROTO_HOST（与该文件内容相同），http 地址才去请求。
        site = self.cfg.get('site') or ''
        if site and site.startswith('http'):
            try:
                r = requests.get(site, headers={'User-Agent': UA}, timeout=12, verify=False)
                dm = (r.json() or {}).get('domain', '')
                if dm:
                    self.host = dm
            except Exception:
                pass
        self.headers = {"User-Agent": UA, "Accept-Encoding": "gzip"}
        self.dataKey = self.cfg['dataKey']
        self.dataIv = self.cfg['dataIv']
        self.uuid = ''.join(random.choice('0123456789ABCDEF') for _ in range(32))
        self.S = requests.Session()
        self.S.verify = False

    # ---------- 加密请求层 ----------
    def _device(self):
        u = self.uuid
        return {"country": "CN", "vName": self.cfg.get('version', '1.0.0.3'),
                "cpuId": "MT6893Z%2FCZA", "young": 0, "facturer": "RemixOS",
                "pkg": self.cfg['pkg'], "uuid": u, "resolution": "1080x2272",
                "mac": "02%3A00%3A00%3A00%3A00", "abid": "397", "model": "Remix OS",
                "plat": "android", "udid": u, "dpi": "440", "net": "1", "lang": "zh",
                "brand": "RemixOS", "density": "2.75", "appName": self.cfg['appName'],
                "cpu": "arm64-v8a", "chid": "10000", "carrier": "%E8%81%94%E9%80%9A",
                "_vOsCode": 34, "vOs": "14", "v": 1, "tenantId": "",
                "vApp": self.cfg.get('version', '1.0.0.3').replace('.', ''),
                "device": 0, "androidID": u.lower()}

    def _public_headers(self):
        t = int(time.time() * 1000)
        r16 = _rnd(16)
        j = self._device()
        vapp = j.get('vApp', '3019')
        j['sig'] = _rsa_b64('%d%s%s' % (t, r16, vapp), self.cfg['publicKey'])
        j['random_str'] = r16
        j['timestamp'] = t
        ecb = _aes_ecb_b64('%d%s' % (t, r16), self.dataIv)
        j['sig2'] = ecb[:8]
        j['sig3'] = ecb[8:]
        inner = json.dumps(j, separators=(',', ':'), ensure_ascii=False)
        params = _aes_cbc_hex(inner, FIXED_KEY, FIXED_KEY)
        return {'User-Agent': UA, 'Accept': 'application/x-protobuf',
                'Content-Type': 'application/x-protobuf',
                'publicParams': json.dumps({'paramsData': params}, separators=(',', ':'))}

    def _secure_body(self, params):
        t = int(time.time() * 1000)
        r1 = _rnd(8)
        qs = '&'.join('%s=%s' % (k, v) for k, v in params.items() if v)
        aes = _aes_ecb_b64(qs + str(t), self.dataKey)
        full = r1 + aes
        body = _pstr(1, full[:20]) + _pstr(2, full[20:]) + _pstr(3, full[20:])
        body += _pint(4, t) + _pstr(5, r1)
        return body

    def _post(self, path, params):
        r = self.S.post(self.host + path, data=self._secure_body(params),
                        headers=self._public_headers(), timeout=20, verify=False)
        res = _pparse(r.content)
        code = res.get(1, [None])[0]
        msg = res.get(2, [b''])[0].decode('utf-8', 'replace') if res.get(2) else ''
        data = res.get(3, [None])[0]
        return code, msg, data

    def _get_json(self, path):
        h = {'User-Agent': UA, 'Accept': 'application/json',
             'Content-Type': 'application/json; charset=utf-8'}
        dev = json.dumps(self._device(), separators=(',', ':'), ensure_ascii=False)
        h['publicParams'] = json.dumps(
            {'paramsData': _aes_cbc_hex(dev, FIXED_KEY, FIXED_KEY)}, separators=(',', ':'))
        r = self.S.get(self.host + path, headers=h, timeout=20, verify=False)
        return r.json()

    # ---------- 数据层 ----------
    def _categories(self):
        """11 个栏目 + 每栏目的筛选条件。"""
        now = time.time()
        if CAT_CACHE['list'] and now - CAT_CACHE['t'] < CAT_TTL:
            return CAT_CACHE['list'], CAT_CACHE['filters']
        try:
            r = self._get_json('/api/v3/drama/getCategory?orderBy=type_id')
        except Exception as e:
            print('[小苹果] getCategory 失败: %s' % e)
            return [], {}
        items = (r or {}).get('data') or []
        classes, filters = [], {}
        for it in items:
            cid = it.get('id')
            name = it.get('name') or ''
            if not cid or not name or name == '公告':
                continue
            cid = str(cid)
            classes.append({"type_id": cid, "type_name": name})
            cu = it.get('converUrl') or ''
            conf = {}
            if cu:
                try:
                    conf = json.loads(cu)
                except Exception:
                    conf = {}
            fi = []
            # jar 版只用 class / lang / area / year / extend_sort 五组筛选
            for key, label in [('class', '类型'), ('area', '地区'), ('lang', '语言'),
                               ('year', '年份'), ('extend_sort', '排序')]:
                vals = conf.get(key) or ''
                if not vals:
                    continue
                opts = [{"n": "全部", "v": ""}]
                for v in str(vals).split(','):
                    v = v.strip()
                    if v:
                        opts.append({"n": v, "v": v})
                if len(opts) > 1:
                    fi.append({"key": key, "name": label, "value": opts})
            if fi:
                filters[cid] = fi
        # App 首页配置里有 typeId → 栏目顺序 / 显示名（与 jar 版一致）
        order_map = self._app_category_order()
        if order_map:
            classes.sort(key=lambda c: order_map.get(c['type_id'], 9999))
        CAT_CACHE['t'] = now
        CAT_CACHE['list'] = classes
        CAT_CACHE['filters'] = filters
        return classes, filters

    def _app_category_order(self):
        """从 App 首页配置取栏目顺序 → {type_id: 序号}。失败返回空 dict。"""
        if APP_CFG['t'] and time.time() - APP_CFG['t'] < APP_CFG_TTL:
            return APP_CFG['map']
        out = {}
        try:
            r = self._get_json('/api/ex/v3/security/tag/list')
            data = (r or {}).get('data')
            if isinstance(data, str):
                # 两层 AES/ECB：dataKey → dataIv（jar 版 a() 方法的用法）
                from Crypto.Cipher import AES
                from Crypto.Util.Padding import unpad
                raw = base64.b64decode(data)
                raw = AES.new(self.dataKey.encode(), AES.MODE_ECB).decrypt(raw)
                raw = unpad(raw, 16)
                raw = base64.b64decode(raw)
                raw = AES.new(self.dataIv.encode(), AES.MODE_ECB).decrypt(raw)
                raw = unpad(raw, 16)
                secs = json.loads(raw.decode('utf-8'))
            elif isinstance(data, list):
                secs = data
            else:
                secs = []
            for i, sec in enumerate(secs):
                tid = sec.get('typeId')
                if tid is not None:
                    out[str(tid)] = i
        except Exception as e:
            print('[小苹果] 首页配置解析失败: %s' % e)
            out = {}
        APP_CFG['t'] = time.time()
        APP_CFG['map'] = out
        return out

    def _app_home(self):
        """App 首页推荐内容（jar 版 homeVideoContent 取 /api/ex/v3/security/tag/list 的 sections）。"""
        try:
            r = self._get_json('/api/ex/v3/security/tag/list')
            data = (r or {}).get('data')
            if isinstance(data, str):
                from Crypto.Cipher import AES
                from Crypto.Util.Padding import unpad
                raw = base64.b64decode(data)
                raw = AES.new(self.dataKey.encode(), AES.MODE_ECB).decrypt(raw)
                raw = unpad(raw, 16)
                raw = base64.b64decode(raw)
                raw = AES.new(self.dataIv.encode(), AES.MODE_ECB).decrypt(raw)
                raw = unpad(raw, 16)
                secs = json.loads(raw.decode('utf-8'))
            elif isinstance(data, list):
                secs = data
            else:
                secs = []
        except Exception as e:
            print('[小苹果] 首页内容失败: %s' % e)
            return []
        vods = []
        for sec in secs:
            if sec.get('name') != '推荐':
                continue
            # 推荐内容在 sections 子层里（每个子节一个 vodList）
            groups = []
            if sec.get('vodList'):
                groups.append(sec)
            for sub in (sec.get('sections') or []):
                groups.append(sub)
            for grp in groups:
                for v in (grp.get('vodList') or []):
                    cover = (v.get('coverImage') or {}).get('path', '')
                    vods.append({
                        "vod_id": str(v.get('id', '')),
                        "vod_name": v.get('name', ''),
                        "vod_pic": cover,
                        "vod_remarks": v.get('remark', '') or '',
                        "vod_content": v.get('brief', '') or '',
                        "vod_actor": v.get('actor', '') or '',
                        "vod_area": v.get('area', '') or '',
                    })
        return vods

    def _list(self, tid, pg, extend):
        """栏目下的节目列表。"""
        extend = extend or {}
        params = {
            'pagesize': '30',
            'typeId1': str(tid),
            'page': str(pg),
            'vodOrderBy': extend.get('extend_sort') or '最新',
            'vodArea': extend.get('area') or '',
            'vodLang': extend.get('lang') or '',
            'vodClass': extend.get('class') or '',
            'vodYear': extend.get('year') or '',
        }
        try:
            code, msg, data = self._post('/api/proto/v5/drama/category', params)
        except Exception as e:
            print('[小苹果] category 失败: %s' % e)
            return [], 1
        if code != 200 or not data:
            return [], 1
        p = _pparse(data)
        out = []
        for b in p.get(1, []):
            f = _pparse(b)
            vid = f.get(3, [0])[0]
            # DramaBean 字段：1=area 4=brief 5=name 7=director 12=actor 13=remark 14=year 15=clazz
            out.append({
                "vod_id": str(vid),
                "vod_name": _dec(f.get(5, [b''])[0]),
                "vod_pic": self._pic(f),
                "vod_remarks": _dec(f.get(13, [b''])[0]),
                "vod_year": _dec(f.get(14, [b''])[0]),
                "vod_area": _dec(f.get(1, [b''])[0]),
                "vod_content": _dec(f.get(4, [b''])[0]),
                "vod_actor": _dec(f.get(12, [b''])[0]),
                "vod_director": _dec(f.get(7, [b''])[0]),
                "type_name": _dec(f.get(15, [b''])[0]),
            })
        total = p.get(16, [0])[0] if p.get(16) else 0
        try:
            pagecount = max(1, int(total) // 30 + (1 if int(total) % 30 else 0))
        except Exception:
            pagecount = 9999
        return out, pagecount

    @staticmethod
    def _pic(f):
        """封面：字段2 是图片直链，前面可能带 0x12 0x78 之类的长度前缀字节。"""
        raw = f.get(2, [b''])[0]
        if not isinstance(raw, bytes):
            return str(raw)
        s = raw.decode('utf-8', 'ignore')
        i = s.find('http')
        return s[i:] if i >= 0 else ''

    def _detail_matrix(self, vid):
        """getDetail → (线路名 → [(集名, path, source, quality), ...], 节目元数据)"""
        try:
            code, msg, data = self._post('/api/proto/v5/drama/getDetail', {'id': str(vid)})
        except Exception as e:
            print('[小苹果] getDetail 失败 %s: %s' % (vid, e))
            return {}, {}
        if code != 200 or not data:
            return {}, {}
        det = _pparse(data)
        meta = {}
        # DramaDetail.proto 字段：1=area 6=intro 9=name 12=director 13=tag
        #                       18=year 25=actor 26=remark
        for k, key in ((9, 'name'), (1, 'area'), (12, 'director'), (25, 'actor'),
                       (6, 'intro'), (26, 'remark'), (18, 'year'), (13, 'tag')):
            for x in det.get(k, []):
                t = _dec(x)
                if t and key not in meta:
                    meta[key] = t
        if not meta.get('pic'):
            raw = det.get(2, [b''])[0]
            if isinstance(raw, bytes):
                s2 = raw.decode('utf-8', 'ignore')
                i = s2.find('http')
                if i >= 0:
                    meta['pic'] = s2[i:]
        if not meta.get('content'):
            meta['content'] = meta.get('intro', '')
        # videos：集号(episode=13) → {线路名(source_cn=10): (集名(title=2), path(4), source(9))}
        # 线路名用 source_cn（画质描述：超级无敌4k/高清4k/4k专线2️⃣…），与 jar 版 getSourceCn() 一致；
        # 集名用 title（数字 1,2,3…），与 jar 版 getTitle() 一致。
        eps = collections.defaultdict(dict)
        order = []
        for v in det.get(29, []):
            f = _pparse(v)
            idx = str(f.get(13, [0])[0])          # episode：稳定集号
            path = _dec(f.get(4, [b''])[0])
            source = _dec(f.get(9, [b''])[0])
            source_cn = _dec(f.get(10, [b''])[0]) or source
            title = _dec(f.get(2, [b''])[0]) or idx
            if idx not in eps:
                order.append(idx)
            if source_cn not in eps[idx]:
                eps[idx][source_cn] = (title, path, source)
        # 集号按数值排序（1,2,3…），非数字的排在后面
        def _epkey(x):
            try:
                return (0, int(x))
            except Exception:
                return (1, x)
        order.sort(key=_epkey)
        lines = collections.OrderedDict()
        for source_cn in collections.OrderedDict.fromkeys(
                sc for idx in order for sc in eps[idx]):
            items = []
            for idx in order:
                if source_cn in eps[idx]:
                    items.append(eps[idx][source_cn])
            if items:
                lines[source_cn] = items
        return lines, meta

    @staticmethod
    def _play_from_of(path, source):
        """vodPlayFrom 必须等于路径前缀，否则服务端原样回显 path（不换签）。"""
        if path.startswith('Ksvideo-'):
            return 'Ksvideo'
        return source

    def _usable_url(self, play_from, play_url):
        """videoUsableUrl → 真实播放地址（失败返回空串）。"""
        try:
            obj = json.dumps({"vodPlayFrom": play_from, "playUrl": play_url},
                             separators=(',', ':'), ensure_ascii=False)
            pid = base64.b64encode(obj.encode()).decode()
            params = json.loads(base64.b64decode(pid))
            code, msg, data = self._post('/api/proto/v5/videoUsableUrl', params)
        except Exception as e:
            print('[小苹果] videoUsableUrl 失败: %s' % e)
            return ''
        if code != 200 or not data:
            return ''
        p = _pparse(data)
        u = p.get(1, [b''])[0]
        return u.decode('utf-8', 'replace') if isinstance(u, bytes) else ''

    @staticmethod
    def _encode_url(u):
        """换签返回的地址路径可能含中文，需百分号编码后才能取流。"""
        try:
            sp = urllib.parse.urlsplit(u)
            return urllib.parse.urlunsplit((sp.scheme, sp.netloc,
                                            urllib.parse.quote(sp.path),
                                            sp.query, sp.fragment))
        except Exception:
            return u

    # ---------- TVBox 接口 ----------
    def homeContent(self, filter):
        classes, filters = self._categories()
        result = {"class": classes, "filters": filters, "list": [], "parse": 0, "jx": 0}
        try:
            result["list"] = self._app_home()[:24]
        except Exception as e:
            print('[小苹果] homeContent 列表失败: %s' % e)
            try:
                vods, _ = self._list('2', '1', {})
                result["list"] = vods[:24]
            except Exception:
                pass
        return result

    def homeVideoContent(self):
        try:
            vods = self._app_home()[:24]
        except Exception:
            vods = []
        if not vods:
            try:
                vods, _ = self._list('2', '1', {})
                vods = vods[:24]
            except Exception:
                vods = []
        return {"list": vods}

    def categoryContent(self, tid, pg, filter, extend):
        extend = extend or {}
        try:
            vods, pagecount = self._list(tid, pg, extend)
        except Exception as e:
            print('[小苹果] categoryContent 失败: %s' % e)
            vods, pagecount = [], 1
        return {"list": vods, "page": int(pg), "pagecount": pagecount,
                "limit": 30, "total": pagecount * 30}

    def detailContent(self, ids):
        vid = ids[0] if ids else ""
        result = {"list": []}
        lines, meta = self._detail_matrix(vid)
        if not lines:
            return result

        # 每条线路一列，线路标识 = base64({vodPlayFrom, playUrl})
        froms, plays = [], []
        for source_cn, items in lines.items():
            froms.append(source_cn)
            col = []
            for title, path, source in items:
                pf = self._play_from_of(path, source)
                obj = json.dumps({"vodPlayFrom": pf, "playUrl": path},
                                 separators=(',', ':'), ensure_ascii=False)
                col.append("%s$%s" % (title, base64.b64encode(obj.encode()).decode()))
            plays.append("#".join(col))

        vod = {
            "vod_id": str(vid),
            "vod_name": meta.get('name', ''),
            "vod_pic": meta.get('pic', ''),
            "vod_year": meta.get('year', ''),
            "vod_area": meta.get('area', ''),
            "vod_actor": meta.get('actor', ''),
            "vod_director": meta.get('director', ''),
            "vod_content": meta.get('content', ''),
            "vod_remarks": meta.get('remark', ''),
            "type_name": meta.get('tag', ''),
            "vod_play_from": "$$$".join(froms),
            "vod_play_url": "$$$".join(plays),
        }
        result["list"] = [vod]
        return result

    def searchContent(self, key, quick, pg="1"):
        result = {"list": [], "page": int(pg) if str(pg).isdigit() else 1}
        try:
            code, msg, data = self._post('/api/proto/v5/drama/search', {
                'searchKeys': key, 'page': str(pg), 'pagesize': '21'})
            if code == 200 and data:
                p = _pparse(data)
                for b in p.get(1, []):
                    f = _pparse(b)
                    result["list"].append({
                        "vod_id": str(f.get(3, [0])[0]),
                        "vod_name": _dec(f.get(5, [b''])[0]),
                        "vod_pic": self._pic(f),
                        "vod_remarks": _dec(f.get(13, [b''])[0]),
                        "vod_year": _dec(f.get(14, [b''])[0]),
                        "vod_content": _dec(f.get(4, [b''])[0]),
                    })
        except Exception as e:
            print('[小苹果] search 失败: %s' % e)
        return result

    def playerContent(self, flag, id, vipFlags):
        url = ""
        try:
            obj = json.loads(base64.b64decode(id).decode('utf-8'))
            pf = obj.get("vodPlayFrom", "")
            pu = obj.get("playUrl", "")
            if pu.startswith('http'):
                url = pu
            else:
                url = self._usable_url(pf, pu)
        except Exception as e:
            print('[小苹果] playerContent 解析失败: %s' % e)
            if id and id.startswith('http'):
                url = id
        url = self._encode_url(url)
        return {"jx": 0, "parse": 0, "url": url, "header": json.dumps(self.headers)}

    def localProxy(self, param):
        return None

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        return ''
