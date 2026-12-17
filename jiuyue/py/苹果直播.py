# -*- coding: utf-8 -*-
"""📡苹果直播（小苹果 APP 直播源 · TVBox/OK影视 lives type=3）

来源：`苹果 • APP`（csp_AppDrama，jar 版）后端 asp.xpgtv 同族的加密接口。
逆向自 9527.jar（classes.dex，AppDrama/SecureRequest/proto 描述符），2026-12-17 全流程实测：
  1. POST /api/v5/find/app/zone          RSARequest{timestamp,sign,fake1,random_str,fake2}
                                          → RSAPublic{str2..str5} 拼接为动态 RSA 公钥
  2. GET  /api/v3/drama/getCategory      分类表（直播 tid=20）
  3. POST /api/proto/v5/drama/category   SecureRequest{aes_encrypt1,aes_encrypt2,aes_fakestr,
                                          timestamp,random_str}（AES-ECB(dataKey)）
                                          直播分类下 4 个专辑：CCTV直播/卫视频道/体育频道/地方卫视
  4. POST /api/proto/v5/drama/getDetail  专辑 → videos[]，path=频道代号（zb-cctv1 / zb-hunws …）
  5. POST /api/proto/v5/videoUsableUrl   频道代号 → 真实播放地址（咪咕等，带签名，当日有效）

liveContent 流程：拉 4 专辑 → 并发换签全部频道 → 输出 m3u。
频道名：CCTV 31 台 / 卫视 46 台 / 体育 2 台为真实台名；地方卫视 322 台 App 侧只给代号，
按代号的省段前缀归组显示（原名保留在清单 JSON 里，见交付的频道清单）。
"""
import json
import time
import base64
import threading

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

HOST_DEFAULT = 'http://122.228.193.199:30399'
FIXED_KEY = 'ed5fdsgucxumegqa'                      # dex 常量：c() 的 AES-CBC 密钥/IV
CHARS = '1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
UA = 'okhttp/3.12.1'

# ext 里缺省值（与 jiuyue 的「苹果 • APP」一致；可被 ext 覆盖）
DEFAULT_EXT = {
    "appName": "小苹果",
    "publicKey": ("MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCduNEnfxGaLuQRk5ABzXHhPV43zi00sCHjLo8BYc+Wi6"
                  "xXm2b4v0i28Sq4WlNCKhseft9fz8kO/qLr6/022o1RcuOU7e4GFL3U9WnNODwRBYSYWd+K8nqpI/tAUDmZ"
                  "EBGRWqjrc7x6aMl3A+xpnWkLbPCLsuhbuuUE3tv09oeOpwIDAQAB"),
    "dataKey": "S0VNDTJHOFHHCNMRAW5IV2TOS2PBPQ==",
    "dataIv": "OC1A06E197EF10CF3F6058CA7A803B5E",
    "pkg": "com.juechufsh.android.xpg1",
    "version": "1.0.0.3",
    "site": "./js/app_xpg_android.txt",
}

# ---------- 频道代号 → 真实台名（App 内线路名是序号，真实名靠这张表） ----------
CCTV_NAMES = {
    'zb-cctv1': 'CCTV-1 综合', 'zb-cctv2': 'CCTV-2 财经', 'zb-cctv3': 'CCTV-3 综艺',
    'zb-cctv4': 'CCTV-4 中文国际', 'zb-cctv5': 'CCTV-5 体育', 'zb-cctv5p': 'CCTV-5+ 体育赛事',
    'zb-cctv6': 'CCTV-6 电影', 'zb-cctv7': 'CCTV-7 国防军事', 'zb-cctv8': 'CCTV-8 电视剧',
    'zb-cctv9': 'CCTV-9 纪录', 'zb-cctv10': 'CCTV-10 科教', 'zb-cctv11': 'CCTV-11 戏曲',
    'zb-cctv12': 'CCTV-12 社会与法', 'zb-cctv13': 'CCTV-13 新闻', 'zb-cctv14': 'CCTV-14 少儿',
    'zb-cctv15': 'CCTV-15 音乐', 'zb-cctv16': 'CCTV-16 奥林匹克', 'zb-cctv17': 'CCTV-17 农业农村',
    'zb-cctv4oz': 'CCTV-4 欧洲', 'zb-cctv4mz': 'CCTV-4 美洲',
    'zb-cgtnwyjl': 'CGTN 纪录', 'zb-cgtnalby': 'CGTN 阿拉伯语', 'zb-cgtnxbyy': 'CGTN 西班牙语',
    'zb-cgtnfy': 'CGTN 法语', 'zb-cgtney': 'CGTN 俄语', 'zb-cgtn': 'CGTN',
    'zb-cctv4k': 'CCTV-4K 超高清', 'zb-cctv8k': 'CCTV-8K 超高清',
    'zb-cctvfyjcpd': '风云剧场', 'zb-cctvdyjcpd': '第一剧场', 'zb-cctvhjjcpd': '怀旧剧场',
}
WS_NAMES = {
    'zjws': '浙江卫视', 'bjws': '北京卫视', 'hunws': '湖南卫视', 'jsws': '江苏卫视',
    'dfws': '东方卫视', 'sdws': '山东卫视', 'gdws': '广东卫视', 'jxws': '江西卫视',
    'henws': '河南卫视', 'hubws': '湖北卫视', 'jlws': '吉林卫视', 'qhws': '青海卫视',
    'hainws': '海南卫视', 'lnws': '辽宁卫视', 'nxws': '宁夏卫视', 'cqws': '重庆卫视',
    'dnws': '东南卫视', 'dwqws': '大湾区卫视', 'ssws': '三沙卫视', 'jjkt': '金鹰卡通',
    'ymkt': '优漫卡通', 'jsjy': '江苏教育', 'sdjy': '山东教育', 'btws': '兵团卫视',
    'hebws': '河北卫视', 'hljws': '黑龙江卫视', 'ybws': '延边卫视', 'xzws': '西藏卫视',
    'xzzy': '西藏藏语', 'sxws': '山西卫视', 'shanxws': '陕西卫视', 'nlws': '农林卫视',
    'nmgws': '内蒙古卫视', 'nmmyws': '内蒙古蒙语卫视', 'hxws': '海峡卫视', 'xmws': '厦门卫视',
    'gsws': '甘肃卫视', 'xjws': '新疆卫视', 'ynws': '云南卫视', 'szws': '深圳卫视',
    'tjws': '天津卫视', 'ahws': '安徽卫视', 'gxws': '广西卫视', 'scws': '四川卫视',
    'gzws': '贵州卫视', 'qhadws': '安多卫视',
}
SPORT_NAMES = {'zb-cctv5': 'CCTV-5 体育', 'zb-cctv5p': 'CCTV-5+ 体育赛事'}

# 地方卫视：代号省段前缀 → 分组名（用于把 322 台按省归组；台名 App 未下发，显示代号）
PROVINCE_PREFIX = [
    ('zj', '浙江'), ('js', '江苏'), ('hun', '湖南'), ('hn', '河南'), ('sh', '上海'),
    ('sx', '山西'), ('gs', '甘肃'), ('yn', '云南'), ('xj', '新疆'), ('jl', '吉林'),
    ('gz', '贵州'), ('fj', '福建'), ('nm', '内蒙古'), ('xz', '西藏'), ('gx', '广西'),
    ('cq', '重庆'), ('cd', '成都'), ('nj', '南京'), ('km', '昆明'), ('zz', '郑州'),
]

CACHE_TTL = 1800          # m3u 缓存秒数（签名地址当日有效，30 分钟足够新）
_CACHE = {'t': 0, 'm3u': ''}
_LOCK = threading.Lock()

ALBUMS = [('CCTV直播', 'zb-cctv', CCTV_NAMES),
          ('卫视频道', 'zb-ws', WS_NAMES),
          ('体育频道', 'zb-sport', SPORT_NAMES)]



# ---------- 纯 Python AES/RSA 降级实现（宿主无 cryptography/pycryptodome 时使用） ----------
def _pkcs7_pad(d):
    n = 16 - len(d) % 16
    return d + bytes([n]) * n


class _PureAES(object):
    """AES-128/192/256 ECB/CBC 最小实现（仅用于直播源换签的小数据量）。"""

    def __init__(self, key):
        self._nk = len(key) // 4
        self._nr = self._nk + 6
        self._key = key
        self._SBOX = self._make_sbox()

    def _make_sbox(self):
        exp = [0] * 510
        log = [0] * 256
        x = 1
        for i in range(255):
            exp[i] = x
            log[x] = i
            x ^= (x << 1) ^ (0x11B if x & 0x80 else 0)
            x &= 0xFF
        for i in range(255):
            exp[i + 255] = exp[i]
        inv = [0] * 256
        for i in range(1, 256):
            inv[i] = exp[255 - log[i]]
        sbox = [0] * 256
        sbox[0] = 0x63
        for i in range(1, 256):
            b = inv[i]
            r = b
            for _ in range(4):
                b = ((b << 1) | (b >> 7)) & 0xFF
                r ^= b
            sbox[i] = r ^ 0x63
        self._EXP = exp
        self._LOG = log
        self._INV = inv
        return sbox

    def _gmul(self, a, b):
        if a and b:
            return self._EXP[(self._LOG[a] + self._LOG[b]) % 255]
        return 0

    def _xtime(self, a):
        return self._EXP[(self._LOG[a] + 8) % 255] if a else 0

    def _expand(self):
        nk, nr = self._nk, self._nr
        w = [list(self._key[i * 4:i * 4 + 4]) for i in range(nk)]
        rcon = 1
        for i in range(nk, 4 * (nr + 1)):
            t = list(w[i - 1])
            if i % nk == 0:
                t = t[1:] + t[:1]
                t = [self._SBOX[x] for x in t]
                t[0] ^= rcon
                rcon = self._xtime(rcon)
            elif nk > 6 and i % nk == 4:
                t = [self._SBOX[x] for x in t]
            w.append([w[i - nk][j] ^ t[j] for j in range(4)])
        self._w = w

    def _add_round(self, s, rk):
        for i in range(4):
            for j in range(4):
                s[j][i] ^= rk[i * 4 + j]

    def _shift_rows(self, s):
        for i in range(1, 4):
            s[i] = s[i][i:] + s[i][:i]

    def _mix_columns(self, s):
        for i in range(4):
            a, b, c, d = s[0][i], s[1][i], s[2][i], s[3][i]
            s[0][i] = self._gmul(a, 2) ^ self._gmul(b, 3) ^ c ^ d
            s[1][i] = a ^ self._gmul(b, 2) ^ self._gmul(c, 3) ^ d
            s[2][i] = a ^ b ^ self._gmul(c, 2) ^ self._gmul(d, 3)
            s[3][i] = self._gmul(a, 3) ^ b ^ c ^ self._gmul(d, 2)

    def encrypt_block(self, block):
        self._expand()
        s = [[block[r + 4 * c] for c in range(4)] for r in range(4)]
        self._add_round(s, self._w[0])
        for rnd_ in range(1, self._nr):
            for i in range(4):
                for j in range(4):
                    s[j][i] = self._SBOX[s[j][i]]
            self._shift_rows(s)
            self._mix_columns(s)
            self._add_round(s, self._w[rnd_ * 4])
        for i in range(4):
            for j in range(4):
                s[j][i] = self._SBOX[s[j][i]]
        self._shift_rows(s)
        self._add_round(s, self._w[self._nr * 4])
        return bytes(s[r][c] for c in range(4) for r in range(4))

    def encrypt_cbc(self, data, iv):
        data = _pkcs7_pad(data)
        out = b''
        prev = iv
        for i in range(0, len(data), 16):
            blk = bytes(x ^ y for x, y in zip(data[i:i + 16], prev))
            prev = self.encrypt_block(blk)
            out += prev
        return out

    def encrypt_ecb(self, data):
        data = _pkcs7_pad(data)
        out = b''
        for i in range(0, len(data), 16):
            out += self.encrypt_block(data[i:i + 16])
        return out


def _asn1_pub(b64spki):
    """解析 RSA SPKI DER -> (n, e)，纯 python。"""
    raw = base64.b64decode(b64spki)

    def rd(o):
        tag = raw[o]
        o += 1
        ln = raw[o]
        o += 1
        if ln & 0x80:
            n = ln & 0x7f
            ln = int.from_bytes(raw[o:o + n], 'big')
            o += n
        return tag, raw[o:o + ln], o + ln

    rd(0)                                   # SEQUENCE
    rd(0)                                   # AlgorithmIdentifier
    tag, bs, _ = rd(0)                      # BIT STRING
    if bs[0] == 0:
        bs = bs[1:]
    rd(0)                                   # RSAPublicKey SEQUENCE
    tag, n, o3 = rd(0)
    while n and n[0] == 0:
        n = n[1:]
    tag, e, _ = rd(o3)
    while e and e[0] == 0:
        e = e[1:]
    return int.from_bytes(n, 'big'), int.from_bytes(e, 'big')


def _rsa_pkcs1_pub(text, pubkey_b64):
    n, e = _asn1_pub(pubkey_b64)
    k = (n.bit_length() + 7) // 8
    m = text.encode()
    ps_len = k - 3 - len(m)
    alpha = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    ps = bytes(random.choice(alpha).encode() for _ in range(ps_len))
    em = b'\x00\x02' + ps + b'\x00' + m
    c = pow(int.from_bytes(em, 'big'), e, n)
    return base64.b64encode(c.to_bytes(k, 'big')).decode()


def _rnd(n):
    return ''.join(random.choice(CHARS) for _ in range(n))


import random
import urllib.parse


def _aes_ecb_b64(text, key):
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
    try:
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives.serialization import load_der_public_key
        pub = load_der_public_key(base64.b64decode(pubkey_b64))
        return base64.b64encode(pub.encrypt(text.encode(), padding.PKCS1v15())).decode()
    except ImportError:
        return _rsa_pkcs1_pub(text, pubkey_b64)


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


class Spider(Spider):
    def getName(self):
        return '苹果直播'

    def init(self, ext=''):
        self.cfg = dict(DEFAULT_EXT)
        if isinstance(ext, str) and ext.strip().startswith('{'):
            try:
                self.cfg.update(json.loads(ext))
            except Exception:
                pass
        self.host = self.cfg.get('host') or HOST_DEFAULT
        # site 文件里的 domain 优先（与 jar 版 init 一致）
        site = self.cfg.get('site') or ''
        if site and not site.startswith('./'):
            try:
                r = requests.get(site, headers={'User-Agent': UA}, timeout=12, verify=False)
                dm = r.json().get('domain', '')
                if dm:
                    self.host = dm
            except Exception:
                pass
        self.dataKey = self.cfg['dataKey']
        self.dataIv = self.cfg['dataIv']
        self.uuid = ''.join(random.choice('0123456789ABCDEF') for _ in range(32))
        self.S = requests.Session()
        self.S.verify = False

    # ---------- 协议层 ----------
    def _device(self):
        u = self.uuid
        return {"country": "CN", "vName": self.cfg.get('version', '1.0.0.3'),
                "cpuId": "MT6893Z%2FCZA", "young": 0, "facturer": "RemixOS",
                "pkg": self.cfg['pkg'], "uuid": u, "resolution": "1080x2272",
                "mac": "02%3A00%3A00%3A00%3A00%3A00", "abid": "397", "model": "Remix OS",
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
    def _albums(self, tid='20'):
        code, msg, data = self._post('/api/proto/v5/drama/category',
                                     {'pagesize': '50', 'typeId1': tid, 'page': '1',
                                      'vodOrderBy': '最新'})
        if code != 200 or not data:
            raise RuntimeError('category code=%s msg=%s' % (code, msg))
        page = _pparse(data)
        out = []
        for b in page.get(1, []):
            f = _pparse(b)
            aid = f.get(3, [0])[0]
            nm = f.get(5, [b''])[0]
            nm = nm.decode('utf-8', 'replace') if isinstance(nm, bytes) else nm
            out.append((nm, aid))
        return out

    def _videos(self, aid):
        code, msg, data = self._post('/api/proto/v5/drama/getDetail', {'id': str(aid)})
        if code != 200 or not data:
            return []
        det = _pparse(data)
        out = []
        for v in det.get(29, []):
            f = _pparse(v)
            path = f.get(4, [b''])[0]
            path = path.decode('utf-8', 'replace') if isinstance(path, bytes) else path
            out.append(path)
        return out

    def _play_url(self, code):
        pid = base64.b64encode(json.dumps(
            {"vodPlayFrom": "cctv", "playUrl": code}, separators=(',', ':')).encode()).decode()
        params = json.loads(base64.b64decode(pid))
        code_, msg, data = self._post('/api/proto/v5/videoUsableUrl', params)
        if code_ != 200 or not data:
            return ''
        p = _pparse(data)
        u = p.get(1, [b''])[0]
        return u.decode('utf-8', 'replace') if isinstance(u, bytes) else ''

    def _channel_name(self, album, code):
        code2 = code.replace('zb-', '')
        if album in CCTV_NAMES and code in CCTV_NAMES:
            return CCTV_NAMES[code]
        if album == '体育频道':
            return SPORT_NAMES.get(code, code)
        if album == '卫视频道':
            return WS_NAMES.get(code2, code)
        if album == 'CCTV直播':
            return CCTV_NAMES.get(code, code)
        # 地方卫视：App 未下发台名，按代号的省前缀归组显示
        low = code2.lower()
        for pre, prov in PROVINCE_PREFIX:
            if low.startswith(pre) and low != pre:
                return '%s·%s' % (prov, code2)
        return '地方·%s' % code2

    def _group_of(self, album, code):
        if album == 'CCTV直播':
            return '央视频道'
        if album == '卫视频道':
            return '卫视频道'
        if album == '体育频道':
            return '体育频道'
        low = code.replace('zb-', '').lower()
        for pre, prov in PROVINCE_PREFIX:
            if low.startswith(pre) and low != pre:
                return '地方·%s' % prov
        return '地方卫视'

    def _build_m3u(self):
        albums = self._albums('20')
        jobs = []          # (分组, 频道名, 代号)
        for nm, aid in albums:
            for code in self._videos(aid):
                jobs.append((self._group_of(nm, code), self._channel_name(nm, code), code))
        # 并发换签
        results = [None] * len(jobs)

        def work(i):
            for attempt in range(2):
                try:
                    u = self._play_url(jobs[i][2])
                    if u:
                        results[i] = u
                        return
                except Exception:
                    pass
                time.sleep(0.4)

        sem_n = 12
        threads = []
        for chunk in range(0, len(jobs), sem_n):
            del threads[:]
            for i in range(chunk, min(chunk + sem_n, len(jobs))):
                th = threading.Thread(target=work, args=(i,))
                th.daemon = True
                th.start()
                threads.append(th)
            for th in threads:
                th.join()
        lines = ['#EXTM3U']
        for (grp, name, code), url in zip(jobs, results):
            if not url:
                continue
            lines.append('#EXTINF:-1 group-title="%s",%s' % (grp, name))
            lines.append(url)
        return '\n'.join(lines)

    # ---------- TVBox 接口 ----------
    def liveContent(self, url):
        now = time.time()
        with _LOCK:
            if _CACHE['m3u'] and now - _CACHE['t'] < CACHE_TTL:
                return _CACHE['m3u']
        try:
            m3u = self._build_m3u()
        except Exception as e:
            print('[苹果直播] liveContent 失败: %s' % e)
            return ''
        with _LOCK:
            _CACHE['t'] = time.time()
            _CACHE['m3u'] = m3u
        return m3u

    # 以下接口空实现（直播源不需要）
    def homeContent(self, flag):
        return {}

    def homeVideoContent(self):
        return {}

    def categoryContent(self, tid, pg, filter, ext):
        return {}

    def detailContent(self, ids):
        return {}

    def searchContent(self, key, quick, pg='1'):
        return {}

    def playerContent(self, flag, id, vipFlags):
        return {}

    def localProxy(self, params):
        return []

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        return ''
