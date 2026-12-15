# -*- coding: utf-8 -*-
"""
南瓜影视（Python 版）
由「幸福年年/星微vip/py/南瓜影视.js」(drpy2) 1:1 移植。

上游为明文 REST + JSON，无鉴权、无签名、无加密、无本地代理：
    /api/home            首页分类 / 推荐 / 筛选项
    /api/config          图片前缀 storageBases、站点 URL
    /api/channel/{tid}   分类列表
    /api/search          搜索
    /api/video/{id}      详情（播放地址直接给出）
播放：{parse:0, url:原地址, header:{"User-Agent":"ExoPlayer"}}

说明：JS 版为防精度丢失，把 15 位以上整数 ID 用正则转成字符串；
Python 的 int 无精度问题，故该正则不需要移植。
"""
import json
import math
import re
import sys
import urllib.parse

sys.path.append('..')
from base.spider import Spider

try:
    import requests
except ImportError:  # 兜底：极简环境用标准库
    requests = None
    import urllib.request


class Spider(Spider):

    BASE = 'https://api.apinangua.com'
    SITE_URL = 'https://nangua.tv'
    HDR = {
        'User-Agent': ('jqtfgshv.gwmzbj.ymfxzmmrhh/47 (Linux; U; Android 16; '
                       'zh_CN; Xiaomi 17 Ultra; Build/BP2A.250605.031.A3; '
                       'Cronet/143.0.7445.0)'),
        'Content-Type': 'application/json'
    }
    PLAY_HDR = {'User-Agent': 'ExoPlayer'}
    CH_SIZE = 30
    SEARCH_SIZE = 30
    SORT_OPTS = [
        {'n': '最新', 'v': 'new'},
        {'n': '最热', 'v': 'hot'},
        {'n': '评分', 'v': 'rating'}
    ]

    def __init__(self):
        self.imgBases = []
        self.classes = []
        self.homeList = []
        self.fopt = {'_region': [], '_year': []}
        self.homeReady = False

    # ---------- 基础方法 ----------

    def getName(self):
        return '南瓜影视'

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    def localProxy(self, params):
        pass

    def init(self, extend=''):
        """支持 ext：host / site 覆盖，或直接给一个 http(s) 地址作为 host"""
        try:
            ext = extend
            if isinstance(ext, str) and ext.strip().startswith('{'):
                try:
                    ext = json.loads(ext)
                except Exception:
                    pass
            if isinstance(ext, dict):
                cfg = ext.get('ext', ext)
                if isinstance(cfg, dict):
                    if cfg.get('host'):
                        self.BASE = str(cfg['host']).rstrip('/')
                    if cfg.get('site'):
                        self.SITE_URL = str(cfg['site'])
            elif isinstance(ext, str) and re.match(r'^https?://', ext.strip()):
                self.BASE = ext.strip().rstrip('/')
        except Exception:
            pass

        # /api/config 提供图片前缀（相对路径封面拼接用）
        try:
            cfg = self._req('/api/config')
            data = cfg.get('data') if isinstance(cfg, dict) else None
            if isinstance(cfg, dict) and str(cfg.get('code')) == '0' and isinstance(data, dict):
                bases = data.get('storageBases')
                if isinstance(bases, list):
                    self.imgBases = [str(b) for b in bases
                                     if re.match(r'^https?://', str(b), re.I)]
                site = data.get('site')
                if isinstance(site, dict) and site.get('url'):
                    self.SITE_URL = str(site['url'])
        except Exception as e:
            print('读取 config 失败: %s' % e)

    # ---------- 网络与工具 ----------

    def _req(self, path, params=None):
        """GET 请求；返回业务 JSON（code=0 为成功），失败返回 None"""
        url = self.BASE + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None and v != ''}
            if clean:
                url += '?' + urllib.parse.urlencode(clean)
        try:
            if requests:
                r = requests.get(url, headers=self.HDR, timeout=15)
                if r.status_code != 200:
                    return None
                return r.json()
            req = urllib.request.Request(url, headers=self.HDR)
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except Exception as e:
            print('请求失败 %s: %s' % (path, e))
            return None

    def _pic(self, pic):
        pic = str(pic or '')
        if pic and not re.match(r'^https?://', pic, re.I) and self.imgBases:
            pic = self.imgBases[0].rstrip('/') + '/' + pic.lstrip('/')
        return pic

    def _to_int(self, value):
        try:
            return int(value) or 0
        except (TypeError, ValueError):
            return 0

    def _vod(self, t):
        """列表项 -> VOD 字典"""
        if not isinstance(t, dict) or t.get('id') is None:
            return None
        s = lambda v: '' if v is None else str(v)
        v = {
            'vod_id': str(t.get('id')),
            'vod_name': s(t.get('title')),
            'vod_pic': self._pic(t.get('cover') or t.get('wide') or ''),
            'vod_remarks': s(t.get('latest') or t.get('category')),
            'vod_year': self._to_int(t.get('year')),
            'vod_area': s(t.get('region')),
            'vod_lang': s(t.get('language')),
            'vod_director': s(t.get('director'))
        }
        actors = t.get('actors')
        if isinstance(actors, list) and actors:
            v['vod_actor'] = ','.join(str(a) for a in actors)
        if t.get('rating') is not None:
            v['vod_score'] = str(t.get('rating'))
        return v

    def _opts(self, arr):
        out = [{'n': '全部', 'v': 'all'}]
        seen = {}
        for x in arr or []:
            a = str(x or '').strip()
            if a and a not in seen:
                seen[a] = 1
                out.append({'n': a, 'v': a})
        return out

    def _filters(self, tid):
        f = self.fopt or {}
        return [
            {'key': 'genre', 'name': '类型', 'init': 'all',
             'value': self._opts(f.get(tid, []))},
            {'key': 'region', 'name': '地区', 'init': 'all',
             'value': self._opts(f.get('_region', []))},
            {'key': 'year', 'name': '年份', 'init': 'all',
             'value': self._opts(f.get('_year', []))},
            {'key': 'sort', 'name': '排序', 'init': 'new', 'value': self.SORT_OPTS}
        ]

    # ---------- 首页数据 ----------

    def _home_ready(self):
        """一次性构建 classes / fopt / homeList（对应 JS 的 c()）"""
        if self.homeReady:
            return True

        d = self._req('/api/home')
        data = d.get('data') if isinstance(d, dict) else None
        if not isinstance(d, dict) or str(d.get('code')) != '0' or not isinstance(data, dict):
            # 降级：首页接口不可用时改用电影热榜
            self.classes = []
            self.fopt = {'_region': [], '_year': []}
            self.homeList = []
            fb = self._req('/api/channel/movie',
                           {'sort': 'hot', 'size': self.CH_SIZE, 'page': 1})
            fbdata = fb.get('data') if isinstance(fb, dict) else None
            if isinstance(fb, dict) and str(fb.get('code')) == '0' and isinstance(fbdata, dict):
                for item in (fbdata.get('list') or []):
                    v = self._vod(item)
                    if v:
                        self.homeList.append(v)
            self.homeReady = True
            return True

        rows = data.get('rows') or []
        tiles = data.get('tv_tiles') or []
        hero = data.get('hero') or []

        # 分类
        classes, seen_cls = [], {}
        for row in rows:
            ch = str(row.get('channel') or '')
            if ch and ch not in seen_cls:
                seen_cls[ch] = 1
                classes.append({'type_id': ch, 'type_name': str(row.get('name') or ch)})
        for tile in tiles:
            key = str(tile.get('key') or '')
            if key and key != 'featured' and key not in seen_cls:
                seen_cls[key] = 1
                classes.append({'type_id': key, 'type_name': str(tile.get('title') or key)})
        self.classes = classes

        # 首页推荐（hero + rows 的 videos/ranking，按 vod_id 去重）
        home, seen_vod = [], {}

        def add(x):
            v = self._vod(x)
            if v and v['vod_id'] and v['vod_name'] and v['vod_id'] not in seen_vod:
                seen_vod[v['vod_id']] = 1
                home.append(v)

        for x in hero:
            add(x)

        # 筛选项：每个频道自己的类型 + 全局地区/年份
        fopt = {'_region': [], '_year': []}
        seen_region, seen_year = {}, {}
        for row in rows:
            ch = str(row.get('channel') or '')
            genre = fopt.setdefault(ch, [])
            seen_genre = {}
            for x in (list(row.get('videos') or []) + list(row.get('ranking') or [])):
                add(x)
                g = str(x.get('category') or '').strip()
                if g and g not in seen_genre:
                    seen_genre[g] = 1
                    genre.append(g)
                reg = str(x.get('region') or '').strip()
                if (reg and not re.search(r'[/\s]', reg) and reg != '其它'
                        and reg not in seen_region):
                    seen_region[reg] = 1
                    fopt['_region'].append(reg)
                yr = str(x.get('year') or '').strip()
                if re.match(r'^\d{4}$', yr) and yr not in seen_year:
                    seen_year[yr] = 1
                    fopt['_year'].append(yr)
        for x in hero:
            reg = str(x.get('region') or '').strip()
            if (reg and not re.search(r'[/\s]', reg) and reg != '其它'
                    and reg not in seen_region):
                seen_region[reg] = 1
                fopt['_region'].append(reg)
            yr = str(x.get('year') or '').strip()
            if re.match(r'^\d{4}$', yr) and yr not in seen_year:
                seen_year[yr] = 1
                fopt['_year'].append(yr)
        fopt['_year'].sort(key=lambda y: -self._to_int(y))
        self.fopt = fopt
        self.homeList = home
        self.homeReady = True
        return True

    # ---------- Spider 标准接口 ----------

    def homeContent(self, filter):
        self._home_ready()
        filters = {}
        for c in self.classes:
            filters[c['type_id']] = self._filters(c['type_id'])
        return {'class': list(self.classes), 'filters': filters}

    def homeVideoContent(self):
        self._home_ready()
        return {'list': self.homeList}

    def categoryContent(self, tid, pg, filter, extend):
        if tid == 'home':
            self._home_ready()
            return {'list': self.homeList, 'page': 1, 'pagecount': 1}

        self._home_ready()
        page = self._to_int(pg) or 1
        ext = extend or {}
        if isinstance(ext, str):
            try:
                ext = json.loads(ext)
            except Exception:
                ext = {}
        if not isinstance(ext, dict):
            ext = {}

        params = {'page': page, 'size': self.CH_SIZE}
        for k in ('genre', 'region', 'year'):
            v = ext.get(k)
            if v and v != 'all':
                params[k] = v
        sort = ext.get('sort')
        params['sort'] = sort if sort and sort != 'all' else 'new'

        d = self._req('/api/channel/' + urllib.parse.quote(str(tid), safe=''), params)
        videos, pagecount = [], page
        data = d.get('data') if isinstance(d, dict) else None
        if isinstance(d, dict) and str(d.get('code')) == '0' and data is not None:
            items = data if isinstance(data, list) else (data.get('list') or [])
            for x in items:
                v = self._vod(x)
                if v:
                    videos.append(v)
            if isinstance(data, dict):
                total = self._to_int(data.get('total'))
                size = self._to_int(data.get('size')) or self.CH_SIZE
                if total > 0:
                    pagecount = int(math.ceil(total / float(size)))
                else:
                    pagecount = page
                if len(videos) < size:
                    pagecount = page
        return {'list': videos, 'page': page, 'pagecount': pagecount}

    def searchContent(self, key, quick, pg='1'):
        page = self._to_int(pg) or 1
        d = self._req('/api/search',
                      {'q': str(key or ''), 'page': page, 'size': self.SEARCH_SIZE})
        videos, pagecount = [], page
        data = d.get('data') if isinstance(d, dict) else None
        if isinstance(d, dict) and str(d.get('code')) == '0' and data is not None:
            items = data if isinstance(data, list) else (data.get('list') or [])
            for x in items:
                v = self._vod(x)
                if v:
                    videos.append(v)
            if isinstance(data, dict):
                total = self._to_int(data.get('total'))
                size = self._to_int(data.get('size')) or self.SEARCH_SIZE
                if total > 0:
                    pagecount = int(math.ceil(total / float(size)))
                else:
                    pagecount = page
                if len(videos) < size:
                    pagecount = page
        return {'list': videos, 'page': page, 'pagecount': pagecount}

    def detailContent(self, ids):
        vid = str(ids[0] if isinstance(ids, (list, tuple)) else ids)
        d = self._req('/api/video/' + urllib.parse.quote(vid, safe=''))
        result = []
        data = d.get('data') if isinstance(d, dict) else None
        if isinstance(d, dict) and str(d.get('code')) == '0' and isinstance(data, dict):
            s = lambda v: '' if v is None else str(v)
            content = s(data.get('description'))
            content = re.sub(r'<[^>]*>', '', content)
            for a, b in (('&nbsp;', ' '), ('&amp;', '&'), ('&quot;', '"'),
                         ('&#39;', "'"), ('&lt;', '<'), ('&gt;', '>')):
                content = content.replace(a, b)
            content = re.sub(r'[ \t]+', ' ', content).strip()

            vod = {
                'vod_id': str(data.get('id')),
                'vod_name': s(data.get('title')),
                'vod_pic': self._pic(data.get('cover') or data.get('wide') or ''),
                'vod_year': self._to_int(data.get('year')),
                'vod_remarks': s(data.get('latest') or data.get('category')),
                'vod_content': content,
                'vod_area': s(data.get('region')),
                'vod_lang': s(data.get('language')),
                'vod_director': s(data.get('director')),
                'type_name': s(data.get('category'))
            }
            actors = data.get('actors')
            vod['vod_actor'] = ','.join(str(a) for a in actors) if isinstance(actors, list) else ''
            if data.get('rating') is not None:
                vod['vod_score'] = str(data.get('rating'))

            froms, plays = [], []
            for src in (data.get('sources') or []):
                eps = src.get('episodes') or []
                if not eps:
                    continue
                froms.append(s(src.get('name') or '线路'))
                parts = []
                for ep in eps:
                    u = s(ep.get('url'))
                    if u:
                        parts.append(s(ep.get('name')) + '$' + u)
                plays.append('#'.join(parts))
            vod['vod_play_from'] = '$$$'.join(froms)
            vod['vod_play_url'] = '$$$'.join(plays)
            result = [vod]
        return {'list': result}

    def playerContent(self, flag, id, vipFlags):
        """播放地址由 /api/video 直接给出，无需解析"""
        return {'parse': 0, 'playUrl': '', 'url': str(id), 'header': dict(self.PLAY_HDR)}
