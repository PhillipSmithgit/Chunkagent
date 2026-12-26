"""搜索与抓取适配层：provider 可替换（config.SEARCH_PROVIDER / CHUNK_SEARCH_PROVIDER），只收录白名单权威域名。"""
import html as htmlmod
import re
from datetime import datetime
from urllib.parse import urlparse

import httpx

from .. import config

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _strip_tags(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(s or ""))).strip()


def is_authority(url, whitelist=None):
    host = (urlparse(str(url or "")).hostname or "").lower()
    if not host:
        return False
    wl = config.SEARCH_WHITELIST if whitelist is None else whitelist
    return any(host == d or host.endswith("." + d) for d in wl)


_PROVIDERS = {}


def register_provider(cls):
    _PROVIDERS[cls.name] = cls
    return cls


class SearchProvider:
    name = ""

    def search(self, query, limit):
        raise NotImplementedError


@register_provider
class BingHtmlProvider(SearchProvider):
    name = "bing_html"
    url = "https://cn.bing.com/search"

    def search(self, query, limit):
        r = httpx.get(
            self.url, params={"q": query, "mkt": "zh-CN"},
            headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"},
            timeout=config.SEARCH_TIMEOUT, follow_redirects=True,
        )
        r.raise_for_status()
        out = []
        for block in re.findall(r'<li class="b_algo".*?</li>', r.text, re.S):
            m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not m:
                continue
            url = htmlmod.unescape(m.group(1))
            title = htmlmod.unescape(_strip_tags(m.group(2)))
            sm = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
            snippet = htmlmod.unescape(_strip_tags(sm.group(1))) if sm else ""
            out.append({"title": title, "url": url, "snippet": snippet})
            if len(out) >= limit:
                break
        return out


def get_provider(name=None):
    key = (name or config.SEARCH_PROVIDER or "bing_html").strip()
    cls = _PROVIDERS.get(key)
    if cls is None:
        raise ValueError(f"未知搜索源：{key}（可选：{', '.join(sorted(_PROVIDERS))}）")
    return cls()


def web_search(query, max_results=None, provider=None):
    limit = int(max_results or config.SEARCH_MAX_RESULTS)
    res = {"provider": provider or config.SEARCH_PROVIDER, "query": query, "results": [],
           "filtered_out": 0, "error": None}
    try:
        p = get_provider(provider)
        res["provider"] = p.name
        raw = p.search(query, max(limit * 3, 10))
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"
        return res
    for it in raw or []:
        if is_authority(it.get("url")):
            res["results"].append(it)
            if len(res["results"]) >= limit:
                break
        else:
            res["filtered_out"] += 1
    return res


def _html_to_text(html):
    s = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", str(html or ""))
    s = re.sub(r"(?s)<!--.*?-->", " ", s)
    s = re.sub(r"(?i)</?(p|div|br|tr|li|h[1-6]|table|section|article)[^>]*>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = htmlmod.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def web_fetch(url, timeout=None, max_chars=None):
    out = {"url": url, "fetched_at": _now(), "ok": False, "status": None,
           "title": "", "text": "", "chars": 0, "error": None}
    if not is_authority(url):
        out["error"] = "非白名单权威域名，拒绝抓取"
        return out
    try:
        r = httpx.get(
            url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"},
            timeout=timeout or config.SEARCH_TIMEOUT, follow_redirects=True,
        )
        out["status"] = r.status_code
        if r.status_code >= 400:
            out["error"] = f"HTTP {r.status_code}"
            return out
        if not is_authority(str(r.url)):
            out["error"] = f"重定向到非白名单域名：{urlparse(str(r.url)).hostname}"
            return out
        ctype = (r.headers.get("content-type") or "").lower()
        if ctype and not any(x in ctype for x in ("html", "text", "xml")):
            out["error"] = f"不支持的内容类型：{ctype[:60]}"
            return out
        r.encoding = r.charset_encoding or "utf-8"
        html = r.text
        tm = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
        out["title"] = htmlmod.unescape(_strip_tags(tm.group(1))) if tm else ""
        text = _html_to_text(html)
        limit = int(max_chars or config.FETCH_MAX_CHARS)
        # 反爬校验页通常只剩十几到几十字的 JS/验证文案
        if len(text) < 120:
            out["error"] = f"页面正文过短（{len(text)} 字），可能是反爬校验页或空页"
            out["text"], out["chars"] = text[:limit], min(len(text), limit)
            return out
        # 超长页面保留首尾：公布信息在页首、施行日期常在末条
        if len(text) > limit:
            head_len = int(limit * 0.8)
            text = text[:head_len] + " ……（中间省略）…… " + text[-(limit - head_len):]
        out.update({"ok": True, "text": text, "chars": len(text)})
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    return out
