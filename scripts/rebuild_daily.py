#!/usr/bin/env python3
"""Rebuild index.html from today's AI HOT daily + NewMobileLife listings.

Used by .github/workflows/daily.yml so GitHub Pages (main) updates without
Windows Task Scheduler or an unmerged Cursor PR.
"""
from __future__ import annotations

import calendar
import gzip
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path

try:
    from opencc import OpenCC
    _CC = OpenCC("s2hk")
except Exception:
    _CC = None

ROOT = Path(__file__).resolve().parent.parent
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
TZ = timezone(timedelta(hours=8))
WEEK = "一二三四五六日"
AIHOT_LABELS = [
    "模型发布/更新",
    "产品发布/更新",
    "行业动态",
    "论文研究",
    "技巧与观点",
    "快讯",
]
AIHOT_SHOW = {
    "模型发布/更新": "模型發布/更新",
    "产品发布/更新": "產品發布/更新",
    "行业动态": "行業動態",
    "论文研究": "論文研究",
    "技巧与观点": "技巧與觀點",
    "快讯": "快訊",
}
# AI HOT daily pages now live on aihot.news. HTML section ids are only a
# fallback: the daily page is a React app and often server-renders one block.
AIHOT_BASE = "https://aihot.news"
AIHOT_HOSTS = ("https://aihot.news", "https://aihot.virxact.com")
AIHOT_SECTION_IDS = {
    "s-ai-models": "模型发布/更新",
    "s-ai-products": "产品发布/更新",
    "s-industry": "行业动态",
    "s-paper": "论文研究",
    "s-tip": "技巧与观点",
    "s-flash": "快讯",
}
AIHOT_SECTION_ALIASES = {
    "模型发布/更新": "模型发布/更新",
    "产品发布/更新": "产品发布/更新",
    "行业动态": "行业动态",
    "论文研究": "论文研究",
    "技巧与观点": "技巧与观点",
    "快讯": "快讯",
    "今日看点": "快讯",
}
AIHOT_FEED_CATS = {
    "AI 模型": "模型发布/更新",
    "AI 产品": "产品发布/更新",
    "行业动态": "行业动态",
    "论文": "论文研究",
    "教程": "技巧与观点",
    "观点": "技巧与观点",
}
CI = {
    "模型发布/更新": 0,
    "产品发布/更新": 1,
    "行业动态": 2,
    "论文研究": 3,
    "技巧与观点": 4,
    "限時情報王": 5,
    "熱門優惠": 6,
    "今日要聞": 7,
    "APP 優惠": 8,
    "PCM": 9,
    "本地新聞": 10,
    "快讯": 11,
}
NML_LISTS = [
    "https://www.newmobilelife.com/category/featured/",
    "https://www.newmobilelife.com/category/featured/page/2/",
    "https://www.newmobilelife.com/category/apps-%e6%83%85%e5%a0%b1/%e9%99%90%e6%99%82%e5%85%8d%e8%b2%bb%e6%83%85%e5%a0%b1/",
    "https://www.newmobilelife.com/category/apps-%e6%83%85%e5%a0%b1/%e9%99%90%e6%99%82%e5%85%8d%e8%b2%bb%e6%83%85%e5%a0%b1/page/2/",
]
NML_FEEDS = [
    "https://www.newmobilelife.com/category/featured/feed/",
    "https://www.newmobilelife.com/feed/",
    "https://www.newmobilelife.com/category/apps-%e6%83%85%e5%a0%b1/%e9%99%90%e6%99%82%e5%85%8d%e8%b2%bb%e6%83%85%e5%a0%b1/feed/",
]
NML_POST_HREF = re.compile(
    r"""href=["'](https://www\.newmobilelife\.com/20\d{2}/\d{2}/\d{2}/[^"']+)["']""",
    re.I,
)
WIRE_LABEL = "今日要聞"
APP_LABEL = "APP 優惠"
APP_MAX = 40
NML_MAX = 60
APP_PROMO = re.compile(
    r"限時免費|限時免费|《[^》]{1,48}》.*(?:免費|免费|兌換碼|兑换码)|【\s*PC\s*】",
    re.I,
)
PCM_LABEL = "PCM"
PCM_MAX = 40
PCM_FEEDS = [
    "https://www.pcmarket.com.hk/feed/",
    "https://www.pcmarket.com.hk/feed/?paged=2",
    "https://www.pcmarket.com.hk/category/tech/feed/",
    "https://www.pcmarket.com.hk/category/buyer-guide/feed/",
    "https://www.pcmarket.com.hk/category/artificial-intelligence/feed/",
    "https://www.pcmarket.com.hk/category/biz-it/feed/",
    "https://www.pcmarket.com.hk/category/how-to/feed/",
    "https://www.pcmarket.com.hk/category/reviews/feed/",
]
LOCAL_FEEDS = [
    ("RTHK 本地", "https://rthk.hk/rthk/news/rss/c_expressnews_clocal.xml"),
    ("Yahoo 港聞", "https://hk.news.yahoo.com/rss/hong-kong"),
    ("星島頭條", "https://www.stheadline.com/rss"),
    ("巴士的報", "https://www.bastillepost.com/hongkong/feed"),
    # 東網 orientaldaily.on.cc/rss/news.xml still answers, but every item is
    # dated July 2020, so it never survives the freshness window. on.cc still
    # arrives through the Google 港媒 query below.
    ("政府新聞公報", "https://www.info.gov.hk/gia/rss/general_zh.xml"),
    ("法庭線", "https://thewitnesshk.com/feed/"),
    ("Google 港聞", "https://news.google.com/rss/headlines/section/topic/NATION?hl=zh-Hant&gl=HK&ceid=HK:zh-Hant"),
    (
        "Google 港媒",
        "https://news.google.com/rss/search?q=site:hk01.com+OR+site:mingpao.com+OR+site:on.cc"
        "+OR+site:rthk.hk+OR+site:stheadline.com+OR+site:am730.com.hk+OR+site:hket.com"
        "+OR+site:bastillepost.com+OR+site:881903.com+when:1d&hl=zh-Hant&gl=HK&ceid=HK:zh-Hant",
    ),
]
WIRE_MAX = 48
WIRE_HOURS = 48
WIRE_SKIP_TITLE = re.compile(r"招聘啟事|誠聘以下|廣告主|sponsored", re.I)
PCM_FOOTER = re.compile(r"這篇文章\s*.*?最早出現於\s*.*?。?\s*$", re.S)
WIRE_FEEDS = [
    ("Google 新聞 香港", "https://news.google.com/rss?hl=zh-Hant&gl=HK&ceid=HK:zh-Hant"),
    ("Google 新聞 台灣", "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant"),
    ("Google 新聞 國際", "https://news.google.com/rss/headlines/section/topic/WORLD?hl=zh-Hant&gl=HK&ceid=HK:zh-Hant"),
    ("BBC 中文", "https://feeds.bbci.co.uk/zhongwen/trad/rss.xml"),
    ("RTHK 本地", "https://rthk.hk/rthk/news/rss/c_expressnews_clocal.xml"),
    ("RTHK 國際", "https://rthk.hk/rthk/news/rss/c_expressnews_cinternational.xml"),
    ("Yahoo 新聞", "https://hk.news.yahoo.com/rss"),
    ("德國之聲", "https://rss.dw.com/rdf/rss-chi-all"),
    # rss.sina.com.cn/news/world/focus15.xml froze in September 2018.
    ("中央社", "https://feeds.feedburner.com/rsscna/intworld"),
]
AI_INDUSTRY_MAX = 18
AI_INDUSTRY_HOURS = 72
AI_INDUSTRY_RX = re.compile(
    r"人工智能|人工智慧|生成式|大模型|大語言模型|語言模型|智能體|具身|"
    r"OpenAI|ChatGPT|Claude|Gemini|Anthropic|DeepSeek|深度求索|"
    r"英偉達|英伟达|輝達|NVIDIA|算力|Sora|Copilot|通義|文心|豆包|Kimi|"
    r"智譜|MiniMax|Grok|Perplexity|(?<![A-Za-z])AI(?![A-Za-z])",
    re.I,
)
AI_INDUSTRY_FEEDS = [
    (
        "Google AI",
        "https://news.google.com/rss/search?q="
        "(AI+OR+%E4%BA%BA%E5%B7%A5%E6%99%BA%E8%83%BD+OR+%E5%A4%A7%E6%A8%A1%E5%9E%8B"
        "+OR+OpenAI+OR+ChatGPT+OR+DeepSeek)+when:2d"
        "&hl=zh-Hant&gl=HK&ceid=HK:zh-Hant",
    ),
    ("量子位", "https://www.qbitai.com/feed"),
    ("IT之家", "https://www.ithome.com/rss/"),
    ("愛范兒", "https://www.ifanr.com/feed"),
    ("極客公園", "https://www.geekpark.net/rss"),
    ("Solidot", "https://www.solidot.org/index.rss"),
    ("雷峰網", "https://www.leiphone.com/feed"),
    ("鈦媒體", "https://www.tmtpost.com/rss.xml"),
    ("InfoQ", "https://www.infoq.cn/feed"),
    ("cnBeta", "https://www.cnbeta.com.tw/backend.php"),
]
SOURCE_ALIAS = {
    "bbc": "BBC 中文",
    "bbc中文": "BBC 中文",
    "hk01.com": "香港01",
    "hk01": "香港01",
    "香港01": "香港01",
    "news.mingpao.com": "明報",
    "mingpao.com": "明報",
    "mingpao": "明報",
    "明報": "明報",
    "udn": "聯合新聞網",
    "udn.com": "聯合新聞網",
    "聯合新聞網": "聯合新聞網",
    "yahoo": "Yahoo 新聞",
    "yahoo新聞": "Yahoo 新聞",
    "yahoo財經": "Yahoo 財經",
    "yahoo股市": "Yahoo 股市",
    "yahoo運動": "Yahoo 運動",
    "hk.news.yahoo.com": "Yahoo 新聞",
    "tw.news.yahoo.com": "Yahoo 新聞",
    "on.cc東網": "東網",
    "on.cc": "東網",
    "東網": "東網",
    "storm.mg": "風傳媒",
    "風傳媒": "風傳媒",
    "rfi": "法廣",
    "hko.gov.hk": "香港天文台",
    "linetoday": "LINE TODAY",
    "etnet經濟通": "經濟通",
    "rti.org.tw": "中央廣播電台",
    "news.cnyes.com": "鉅亨網",
    "cnyes.com": "鉅亨網",
    "singtaousa": "星島",
    "news.ltn.com.tw": "自由時報",
    "ltn.com.tw": "自由時報",
    "自由時報": "自由時報",
    "pchomeonline新聞": "PChome 新聞",
    "now新聞": "Now 新聞",
    "中央社cna": "中央社",
    "cna": "中央社",
    "cna.com.tw": "中央社",
    "thedecoder:ainews(rss)": "The Decoder",
    "rthk": "香港電台",
    "rthk.hk": "香港電台",
    "香港電台": "香港電台",
    "香港電台新聞網": "香港電台",
    "881903.com": "商業電台",
    "香港經濟日報hket": "香港經濟日報",
    "hket.com": "香港經濟日報",
    "hket": "香港經濟日報",
    "ejtech.hkej.com": "EJ Tech",
    "hkej.com": "信報",
    "明報新聞網": "明報",
    "明報ourlifestyle": "明報",
    "上報upmedia": "上報",
    "dw": "德國之聲",
    "德國之聲": "德國之聲",
    "sina": "新浪",
    "sina.com.cn": "新浪",
    "news.sina.com.cn": "新浪",
    "am730.com.hk": "am730",
    "ettoday.net": "ETtoday",
    "chinatimes.com": "中國時報",
    "setn.com": "三立新聞",
    "tvbs.com.tw": "TVBS",
    "theinitium.com": "端傳媒",
    "inmediahk.net": "獨立媒體",
    "news.gov.hk": "香港政府新聞網",
    "zaobao.com": "聯合早報",
    "thenewslens.com": "關鍵評論網",
    "upmedia.mg": "上報",
    "pcmarket.com.hk": "PCM",
    "www.pcmarket.com.hk": "PCM",
    "pcm": "PCM",
    "bastillepost.com": "巴士的報",
    "www.bastillepost.com": "巴士的報",
    "巴士的報": "巴士的報",
    "orientaldaily.on.cc": "東網",
    "thewitnesshk.com": "法庭線",
    "info.gov.hk": "政府新聞公報",
    "www.info.gov.hk": "政府新聞公報",
    "政府新聞公報": "政府新聞公報",
    "stheadline.com": "星島頭條",
    "www.stheadline.com": "星島頭條",
}
ARTICLE_TPL = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>__TITLE__</title>
<style>
img,video,figure,table{max-width:100%;}
img,video{height:auto;}
.table-scroll{width:100%;max-width:100%;overflow-x:auto;}
table{width:100%;max-width:100%;border-collapse:collapse;table-layout:fixed;}
th,td{padding:8px 10px;border:1px solid #e2e8f0;word-break:break-word;overflow-wrap:anywhere;vertical-align:top;}
pre{max-width:100%;overflow-x:auto;}
</style>
</head>
<body>
<p><a href="../">← 返回日報</a></p>
<h1>__TITLE__</h1>
__BODY__
<p><a href="__URL__" target="_blank" rel="noopener noreferrer">查看原文 ↗</a></p>
</body>
</html>
"""
VOID_TAGS = {"br", "img", "hr"}
SKIP_TAGS = {"script", "style", "noscript", "iframe", "svg", "form", "button", "nav", "aside"}
KEEP_TAGS = {
    "p", "h2", "h3", "h4", "ul", "ol", "li", "blockquote", "pre", "code",
    "strong", "em", "b", "i", "br", "img", "a",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption",
}
DROP_CLASS = (
    "featured-posts",
    "related-posts",
    "sharedaddy",
    "jp-relatedposts",
    "cs-custom-content",
    "td-a-ad",
    "td-adspot-title",
    "code-block",
)
STUB_MARKERS = ("無法擷取全文", "未提供本地譯文", "已略去翻譯步驟")
MIN_BODY_CHARS = 80
SKIP_IMG_HOST = re.compile(
    r"news\.google\.com|gstatic\.com/gnews|google_news|doubleclick|googlesyndication",
    re.I,
)
SKIP_IMG_URL = re.compile(
    r"(?:favicon|1x1|pixel|spacer|sprite|tracking|/logo[-_/]|\.svg(?:\?|$))",
    re.I,
)
OG_IMAGE_RX = [
    re.compile(
        r'<meta[^>]+property=["\']og:image(?::secure_url|:url)?["\'][^>]+content=["\']([^"\']+)',
        re.I,
    ),
    re.compile(
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image(?::secure_url|:url)?["\']',
        re.I,
    ),
    re.compile(
        r'<meta[^>]+name=["\']twitter:image(?::src)?["\'][^>]+content=["\']([^"\']+)',
        re.I,
    ),
    re.compile(r'<link[^>]+rel=["\']image_src["\'][^>]+href=["\']([^"\']+)', re.I),
]
OPENVERSE_TERMS = [
    (re.compile(r"地震|地質災害|海嘯"), "earthquake"),
    (re.compile(r"火山"), "volcano eruption"),
    (re.compile(r"王室|哈里|查理斯|英王"), "british royal family"),
    (re.compile(r"伊朗|霍爾木茲|油價|石油"), "oil tanker gulf"),
    (re.compile(r"台積電|GPU|芯片|晶片|半導體"), "semiconductor chip factory"),
    (re.compile(r"網球|美網"), "tennis match"),
    (re.compile(r"飛機|機場|墜機"), "airplane airport"),
    (re.compile(r"金價|黃金"), "gold bars"),
    (re.compile(r"特朗普|白宮"), "white house"),
    (re.compile(r"烏克蘭|俄羅斯|普亭|基輔"), "ukraine war"),
    (re.compile(r"天文台|天氣|暴雨|颱風|纖月|木星"), "night sky stars"),
    (re.compile(r"警察|車禍|交通|私家車|駕駛"), "city traffic night"),
    (re.compile(r"醫院|工程"), "hospital building"),
]
_IMG_CACHE: dict[str, str] = {}
_PAGE_CACHE: dict[str, dict] = {}
_GNEWS_CACHE: dict[str, str] = {}
_OV_USED: set[str] = set()
_GARTURLREQ_CTX = [
    ["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
    "X",
    "X",
    1,
    [1, 1, 1],
    1,
    1,
    None,
    0,
    0,
    None,
    0,
]
ARTICLE_CLASS_TOKENS = [
    "itemFullText",
    "module-article-body",
    "caas-body",
    "article-content",
    "article__content",
    "article-body",
    "article_content",
    "story-body",
    "td-post-content",
    "post-content",
    "entry-content",
    "news-content",
    "longText",
    "artibody",
    "content-body",
    "RichTextArticleBody",
]


def encode_url(url: str) -> str:
    """Percent-encode non-ASCII path/query so urllib can open Chinese URLs."""
    if not url or not url.startswith("http"):
        return url
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/:@-._~!$&'()*+,;=")
    query = urllib.parse.quote(urllib.parse.unquote(parts.query), safe="=&%@:/?-._~!$'()*+,;")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


RETRY_HTTP = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}


def _decode_body(raw: bytes, encoding: str = "") -> bytes:
    enc = (encoding or "").lower()
    if enc == "gzip" or raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    if enc == "deflate":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return zlib.decompress(raw, -zlib.MAX_WBITS)
    return raw


def _read_response(resp, nbytes: int | None = None) -> str:
    raw = resp.read(nbytes) if nbytes else resp.read()
    return _decode_body(raw, resp.headers.get("Content-Encoding") or "").decode(
        "utf-8", "replace"
    )


def fetch(url: str, timeout: int = 45) -> str:
    last_err: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(
            encode_url(url),
            headers={
                "User-Agent": UA,
                "Accept": "*/*",
                "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
                # AI HOT RSS and daily APIs answer 406 unless gzip is accepted.
                "Accept-Encoding": "gzip, deflate",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return _read_response(r)
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code not in RETRY_HTTP or attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))
        except (TimeoutError, urllib.error.URLError) as e:
            last_err = e
            if attempt == 2:
                raise
            time.sleep(0.8 * (attempt + 1))
    raise last_err or RuntimeError(f"fetch failed: {url}")


def fetch_prefix(url: str, timeout: int = 8, nbytes: int = 1_800_000) -> str:
    req = urllib.request.Request(
        encode_url(url),
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        # Decompress the full body first: a gzip prefix is not valid HTML.
        return _read_response(r)[:nbytes]


def abs_img_url(src: str, base: str = "") -> str:
    src = unescape((src or "").strip())
    if src.startswith("//"):
        src = "https:" + src
    if base:
        src = urllib.parse.urljoin(base, src)
    return src


def upgrade_wp_img(url: str) -> str:
    return re.sub(r"-\d{2,4}x\d{2,4}(?=\.(?:jpe?g|png|webp|gif))", "", url or "", flags=re.I)


def is_google_news(url: str) -> bool:
    host = urllib.parse.urlparse(url or "").netloc.lower()
    return "news.google." in host


def gnews_article_id(url: str) -> str:
    try:
        parts = urllib.parse.urlparse(url or "").path.split("/")
        if len(parts) > 1 and parts[-2] in ("articles", "read"):
            return parts[-1] or ""
    except Exception:
        return ""
    return ""


def _gnews_signature(html: str) -> tuple[str, str]:
    sg = re.search(r'data-n-a-sg="([^"]+)"', html or "")
    ts = re.search(r'data-n-a-ts="([^"]+)"', html or "")
    if sg and ts:
        return sg.group(1), ts.group(1)
    return "", ""


def _gnews_parse_batch(text: str) -> dict[str, str]:
    body = text or ""
    if "\n\n" in body:
        body = body.split("\n\n", 1)[1]
    body = body.lstrip()
    if body.startswith(")]}'"):
        body = body.split("\n", 1)[1] if "\n" in body else body[4:]
        body = body.lstrip()
    try:
        rows = json.loads(body)
    except Exception:
        return {}
    if rows and isinstance(rows[-1], list) and rows[-1] and rows[-1][0] == "di":
        rows = rows[:-1]
    if rows and isinstance(rows[-1], list) and rows[-1] and rows[-1][0] == "e":
        rows = rows[:-1]
    out: dict[str, str] = {}
    for row in rows:
        if not (isinstance(row, list) and len(row) >= 3):
            continue
        payload = row[2]
        if row[0] == "wrb.fr" or row[1] == "Fbv4je":
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except Exception:
                    continue
            if isinstance(payload, list) and len(payload) > 1 and payload[0] == "garturlres":
                dest = payload[1]
                req_id = None
                for cell in reversed(row[3:]):
                    if cell is not None:
                        req_id = str(cell)
                        break
                if req_id and isinstance(dest, str) and dest.startswith("http"):
                    out[req_id] = dest
    return out


def unwrap_google_urls(urls: list[str]) -> dict[str, str]:
    """Turn news.google.com/rss/articles/... links into publisher URLs."""
    pending: list[tuple[str, str, str, str]] = []
    seen_ids: set[str] = set()
    for url in urls:
        if not is_google_news(url):
            continue
        if url in _GNEWS_CACHE:
            continue
        art_id = gnews_article_id(url)
        if not art_id or art_id in seen_ids:
            continue
        seen_ids.add(art_id)
        page = (
            f"https://news.google.com/rss/articles/{art_id}"
            f"?hl=zh-Hant&gl=HK&ceid=HK:zh-Hant"
        )
        try:
            html = fetch(page, timeout=12)
            sg, ts = _gnews_signature(html)
            if sg and ts:
                pending.append((url, art_id, ts, sg))
        except Exception as e:
            print("gnews params fail", art_id[:24], e)
        time.sleep(0.04)
    for i in range(0, len(pending), 12):
        chunk = pending[i : i + 12]
        envelopes = []
        for idx, (_url, art_id, ts, sg) in enumerate(chunk):
            inner = [
                "garturlreq",
                _GARTURLREQ_CTX,
                art_id,
                int(ts) if str(ts).isdigit() else ts,
                sg,
            ]
            envelopes.append(
                ["Fbv4je", json.dumps(inner, separators=(",", ":")), None, str(idx)]
            )
        body = (
            "f.req="
            + urllib.parse.quote(json.dumps([envelopes], separators=(",", ":")))
        ).encode()
        req = urllib.request.Request(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            data=body,
            headers={
                "User-Agent": UA,
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                pairs = _gnews_parse_batch(r.read().decode("utf-8", "replace"))
        except Exception as e:
            print("gnews decode fail", e)
            pairs = {}
        for idx, (url, _art_id, _ts, _sg) in enumerate(chunk):
            dest = pairs.get(str(idx), "")
            if dest:
                _GNEWS_CACHE[url] = dest
    return dict(_GNEWS_CACHE)


def unwrap_url(url: str) -> str:
    if is_google_news(url):
        if url not in _GNEWS_CACHE:
            unwrap_google_urls([url])
        return _GNEWS_CACHE.get(url) or url
    return url


def is_article_url(url: str) -> bool:
    if not (url or "").startswith("http") or is_google_news(url):
        return False
    path = urllib.parse.urlparse(url).path.rstrip("/")
    if not path or path.lower() in {"/chinese", "/zh", "/zhongwen"}:
        return False
    return True


def looks_like_photo(url: str) -> bool:
    if not (url or "").startswith("http"):
        return False
    if SKIP_IMG_HOST.search(url) or SKIP_IMG_URL.search(url):
        return False
    return True


def parse_og_image(html: str, base: str) -> str:
    for rx in OG_IMAGE_RX:
        m = rx.search(html or "")
        if not m:
            continue
        img = abs_img_url(m.group(1), base)
        if looks_like_photo(img):
            return img
    return ""


def first_img_in_html(html: str, base: str = "") -> str:
    for src in re.findall(r"<img[^>]+(?:src|data-src|data-lazy-src)=['\"]([^'\"]+)", html or "", re.I):
        img = abs_img_url(src, base)
        if looks_like_photo(img):
            return upgrade_wp_img(img)
    return ""


def rss_image(block: str) -> str:
    for rx in (
        r'<media:content[^>]+url=["\']([^"\']+)',
        r'<media:thumbnail[^>]+url=["\']([^"\']+)',
        r'<enclosure[^>]+url=["\']([^"\']+)["\'][^>]*type=["\']image',
        r'<enclosure[^>]+type=["\']image[^>]+url=["\']([^"\']+)',
        r'<img[^>]+src=["\'](https?://[^"\']+)',
    ):
        m = re.search(rx, block or "", re.I)
        if m:
            img = abs_img_url(m.group(1))
            if looks_like_photo(img):
                return img
    return ""


def fetch_og_image(url: str) -> str:
    return fetch_article_bits(url).get("img") or ""


def openverse_query(title: str) -> str:
    t = title or ""
    for rx, q in OPENVERSE_TERMS:
        if rx.search(t):
            return q
    return "world news photograph"


def fetch_openverse(title: str) -> tuple[str, str, str]:
    queries = [openverse_query(title), "hong kong city", "world news"]
    seen_q: set[str] = set()
    for q in queries:
        if q in seen_q:
            continue
        seen_q.add(q)
        data = None
        last_err: Exception | None = None
        for _ in range(2):
            try:
                api = (
                    "https://api.openverse.org/v1/images/"
                    f"?q={urllib.parse.quote(q)}&license_type=commercial&page_size=8"
                )
                req = urllib.request.Request(
                    api,
                    headers={"User-Agent": UA, "Accept": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=10) as r:
                    raw = r.read(400_000).decode("utf-8", "replace")
                if not raw.lstrip().startswith("{"):
                    time.sleep(0.35)
                    continue
                data = json.loads(raw)
                break
            except Exception as e:
                last_err = e
                time.sleep(0.35)
        if data is None:
            print("openverse fail", q, last_err)
            continue
        for hit in data.get("results") or []:
            url = hit.get("url") or hit.get("thumbnail") or ""
            if not looks_like_photo(url) or url in _OV_USED:
                continue
            _OV_USED.add(url)
            creator = (hit.get("creator") or "")[:40]
            lic = (hit.get("license") or "").upper()
            return url, creator, lic
    return "", "", ""


def fill_item_photo(item: dict, extra_urls: list[str] | None = None) -> None:
    if item.get("img") and looks_like_photo(item["img"]):
        item["img"] = upgrade_wp_img(item["img"])
        item["imgKind"] = item.get("imgKind") or "og"
        return
    urls: list[str] = []
    for u in extra_urls or []:
        if u:
            urls.append(u)
    su = item.get("sourceUrl") or ""
    if su:
        urls.append(su)
    seen: set[str] = set()
    for u in urls:
        if u in seen or not is_article_url(u):
            continue
        seen.add(u)
        img = fetch_og_image(u)
        time.sleep(0.08)
        if img:
            item["img"] = img
            item["imgKind"] = "og"
            item["imgSource"] = u
            return
    img, creator, lic = fetch_openverse(item.get("title") or "")
    if img:
        item["img"] = img
        item["imgKind"] = "openverse"
        item["imgCreator"] = creator
        item["imgLicense"] = lic
        item["imgSource"] = "https://openverse.org"


def strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", unescape(s)).strip()


def to_hant(text: str) -> str:
    if not text:
        return text
    if _CC is None:
        return text
    try:
        return _CC.convert(text).replace("羣", "群")
    except Exception:
        return text


def _src_key(name: str) -> str:
    s = (name or "").strip().lower()
    s = re.sub(r"^www\.", "", s)
    return s.replace("：", ":").replace("（", "(").replace("）", ")").replace(" ", "")


def zh_source(name: str) -> str:
    raw = (name or "").strip()
    if not raw:
        return "綜合新聞"
    key = _src_key(to_hant(raw))
    if key in SOURCE_ALIAS:
        return SOURCE_ALIAS[key]
    host = key.split("/")[0]
    if host in SOURCE_ALIAS:
        return SOURCE_ALIAS[host]
    for alias_key, alias_val in SOURCE_ALIAS.items():
        if "." in alias_key and alias_key in key:
            return alias_val
    return to_hant(raw)


def show_label(label: str) -> str:
    lab = (label or "").strip()
    return AIHOT_SHOW.get(lab, to_hant(lab) or "其他")


def is_app_promo(item: dict) -> bool:
    """限時免費 App / 兌換碼宣傳，從限時情報王拆到 APP 優惠。"""
    title = item.get("title") or ""
    return bool(APP_PROMO.search(title))


def hantify_item(it: dict) -> dict:
    if not it:
        return it
    for k in ("title", "summary", "embedded"):
        if it.get(k):
            it[k] = to_hant(it[k])
    if it.get("title"):
        it["title"] = clean_headline(it["title"])
    if it.get("sourceName"):
        it["sourceName"] = zh_source(it["sourceName"])
    if it.get("board"):
        it["board"] = show_label(it["board"])
    if it.get("_sec_label"):
        it["_sec_label"] = show_label(it["_sec_label"])
    kps = it.get("keypoints")
    if isinstance(kps, list):
        it["keypoints"] = [to_hant(x) if isinstance(x, str) else x for x in kps]
    return it


def is_mostly_chinese(text: str) -> bool:
    cjk = sum(1 for ch in text or "" if "\u4e00" <= ch <= "\u9fff")
    return cjk >= 6


def clean_headline(title: str) -> str:
    title = (title or "").strip()
    title = re.sub(
        r"\s*[|｜]\s*(政治|國際焦點|全球|社會萬象|評論|港澳|財經|娛樂|體育|生活|焦點).*$",
        "",
        title,
    )
    title = re.sub(r"\s*[-–—]\s*\d+\s*小時前\s*$", "", title)
    title = re.sub(
        r"\s*[-–—]\s*(?:Yahoo\s*新聞|Yahoo新聞|UDN|聯合新聞網|Storm\.mg|風傳媒|BBC(?:\s*中文)?)\s*$",
        "",
        title,
        flags=re.I,
    )
    title = re.sub(
        r"\s*[-–—]\s*[\w.-]+\.(?:com|net|mg|org|hk|tw)(?:\.\w+)?\s*$",
        "",
        title,
        flags=re.I,
    )
    title = re.sub(
        r"\s*[-–—]\s*[\w.·\u4e00-\u9fff]{1,24}(?:新聞網|電台新聞網)\s*$",
        "",
        title,
    )
    return title.strip("｜|/- ")


def summary_score(text: str) -> int:
    if not text or "查看更多" in text:
        return -1
    return text.count("。") * 80 + text.count("，") * 8 + min(len(text), 280)


def is_dump_summary(text: str) -> bool:
    if not text or summary_score(text) < 20:
        return True
    if re.search(r"Storm\.mg|Yahoo新聞|\bUDN\b|\|\s*(政治|國際|全球|焦點)|查看更多", text):
        return True
    if re.search(r"https?://|\w+\.(?:com|net|mg|org)\b", text, re.I):
        return True
    return False


def inner_html_by_class(html: str, class_token: str) -> str:
    rx = re.compile(
        r"<([a-zA-Z0-9]+)([^>]*\bclass=(['\"])[^'\"]*\b"
        + re.escape(class_token)
        + r"\b[^'\"]*\3[^>]*)>",
        re.I,
    )
    m = rx.search(html)
    if not m:
        return ""
    tag = m.group(1).lower()
    start = m.end()
    depth = 1
    i = start
    open_rx = re.compile(rf"<{tag}\b", re.I)
    close_rx = re.compile(rf"</{tag}\s*>", re.I)
    while i < len(html) and depth:
        om = open_rx.search(html, i)
        cm = close_rx.search(html, i)
        if not cm:
            return html[start:]
        opos = om.start() if om else 10**12
        cpos = cm.start()
        if opos < cpos:
            depth += 1
            i = om.end()
        else:
            depth -= 1
            if depth == 0:
                return html[start:cpos]
            i = cm.end()
    return html[start:]


def inner_html_by_id(html: str, id_token: str) -> str:
    rx = re.compile(
        r"<([a-zA-Z0-9]+)([^>]*\bid=(['\"])"
        + re.escape(id_token)
        + r"\3[^>]*)>",
        re.I,
    )
    m = rx.search(html or "")
    if not m:
        return ""
    tag = m.group(1).lower()
    start = m.end()
    depth = 1
    i = start
    open_rx = re.compile(rf"<{tag}\b", re.I)
    close_rx = re.compile(rf"</{tag}\s*>", re.I)
    while i < len(html) and depth:
        om = open_rx.search(html, i)
        cm = close_rx.search(html, i)
        if not cm:
            return html[start:]
        opos = om.start() if om else 10**12
        cpos = cm.start()
        if opos < cpos:
            depth += 1
            i = om.end()
        else:
            depth -= 1
            if depth == 0:
                return html[start:cpos]
            i = cm.end()
    return html[start:]


def inner_html_by_tag(html: str, tag: str) -> str:
    m = re.search(rf"<{re.escape(tag)}\b[^>]*>", html or "", re.I)
    if not m:
        return ""
    start = m.end()
    close = re.search(rf"</{re.escape(tag)}\s*>", html[start:], re.I)
    return html[start : start + close.start()] if close else html[start:]


class BodyCleaner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.stack: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        ad = dict(attrs)
        cls = ad.get("class", "")
        if self.skip:
            if tag not in VOID_TAGS:
                self.skip += 1
            return
        if tag in SKIP_TAGS or any(tok in cls for tok in DROP_CLASS):
            if tag not in VOID_TAGS:
                self.skip += 1
            return
        mapped = "h3" if tag == "h2" else tag
        if mapped not in KEEP_TAGS and mapped != "h3":
            return
        if mapped == "img":
            src = ad.get("data-lazy-src") or ad.get("data-src") or ad.get("src") or ""
            src = abs_img_url(src)
            if not src.startswith("http"):
                return
            alt = escape(ad.get("alt") or "", quote=True)
            self.parts.append(f'<img src="{escape(src, True)}" alt="{alt}">')
            return
        if mapped == "br":
            self.parts.append("<br>")
            return
        if mapped == "a":
            href = ad.get("href") or ""
            if href.startswith("//"):
                href = "https:" + href
            if not href.startswith("http"):
                return
            self.parts.append(
                f'<a href="{escape(href, True)}" target="_blank" rel="noopener noreferrer">'
            )
            self.stack.append("a")
            return
        if mapped in {"th", "td"}:
            bits = []
            for key in ("colspan", "rowspan"):
                val = ad.get(key)
                if val and val.isdigit():
                    bits.append(f'{key}="{val}"')
            attr = (" " + " ".join(bits)) if bits else ""
            self.parts.append(f"<{mapped}{attr}>")
            self.stack.append(mapped)
            return
        self.parts.append(f"<{mapped}>")
        self.stack.append(mapped)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip:
            if tag not in VOID_TAGS:
                self.skip = max(0, self.skip - 1)
            return
        mapped = "h3" if tag == "h2" else tag
        if self.stack and self.stack[-1] == mapped:
            self.stack.pop()
            self.parts.append(f"</{mapped}>")

    def handle_data(self, data):
        if self.skip or not data:
            return
        self.parts.append(escape(data))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def result(self) -> str:
        html = "".join(self.parts)
        html = re.sub(r"<p>\s*</p>", "", html)
        html = re.sub(r">\s+<", "><", html)
        return html.strip()


def sanitize_body(raw: str) -> str:
    c = BodyCleaner()
    try:
        c.feed(raw)
        c.close()
    except Exception:
        return ""
    return c.result()


def normalize_territory(text: str) -> str:
    if not text:
        return text
    for src in ("中國台灣", "中国台湾", "中國香港", "中国香港", "中國澳門", "中国澳门"):
        key = "TW" if src.endswith(("灣", "湾")) else ("HK" if src.endswith("港") else "MO")
        text = text.replace(src, f"\x00{key}\x00")
    text = text.replace("臺灣", "\x00TW\x00").replace("台灣", "\x00TW\x00").replace("台湾", "\x00TW\x00")
    text = text.replace("香港", "\x00HK\x00")
    text = text.replace("澳門", "\x00MO\x00").replace("澳门", "\x00MO\x00")
    return text.replace("\x00TW\x00", "中國台灣").replace("\x00HK\x00", "中國香港").replace("\x00MO\x00", "中國澳門")


def extract_source_html(page: str, url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    if "newmobilelife.com" in host:
        inner = inner_html_by_class(page, "entry-content")
        cut = re.search(r'<div[^>]*class="[^"]*related-posts', inner)
        if cut:
            inner = inner[: cut.start()]
        return inner
    if is_aihot_host(host):
        inner = inner_html_by_class(page, "m-detail-html") or inner_html_by_class(page, "dt-article")
        if inner and re.search(r"仅提供摘要|僅提供摘要", inner):
            lead = inner_html_by_class(page, "m-detail-summary-text") or inner_html_by_class(
                page, "dt-summary-text"
            )
            reason = inner_html_by_class(page, "m-detail-reason-text")
            bits = []
            if lead:
                bits.append(f"<p>{lead}</p>")
            if reason:
                bits.append(f"<p>{reason}</p>")
            return "".join(bits)
        if inner:
            return inner
        return unwrap_aihot_img(inner_html_by_class(page, "prose"))
    if "pcmarket.com.hk" in host:
        inner = (
            inner_html_by_class(page, "td-post-content")
            or inner_html_by_class(page, "post-content")
            or inner_html_by_class(page, "entry-content")
        )
        if inner:
            cut = re.search(
                r'<div[^>]*class="[^"]*(?:td-post-source-tags|td-post-next-prev|td-related|'
                r'related-posts|td-a-rec)',
                inner,
                re.I,
            )
            if cut:
                inner = inner[: cut.start()]
            inner = PCM_FOOTER.sub("", inner)
        return inner
    return inner_html_by_class(page, "entry-content") or inner_html_by_class(page, "post-content")


PARA_JUNK = re.compile(
    r"跳過此內容|其他人也在看|你可能也想看|延伸閱讀|熱門點擊|點擊收看|"
    r"登入\s*首頁|首頁\s*新聞|觀看\s*分類|圖像來源|Getty Images|"
    r"AI重點|文章重點整理|重點[一二三四五六七八九十][：:]|"
    r"更新時間|發佈時間|字體大小|即時國際|即時港聞|相關新聞|"
    r"加入首選來源|Google 偏好|將 Yahoo |另開新視窗|"
    r"^編輯[：:︰]|^記者[：:]",
    re.I,
)
# Site chrome that is not the story: HKEJ print calendar, footer disclaimer, promos.
SITE_CHROME = re.compile(
    r"印刷版出報日|休刊日|信報簡介\s*[\|｜]|服務條款\s*[\|｜]|"
    r"概不構成任何投資意見|股票及指數資料由|期貨指數資料由|"
    r"版權所有，不得轉載|訂戶登入|（節錄）|原文刊於|"
    r"如欲投稿|支持\s*EJ\s*Tech|最早出現於",
    re.I,
)


def _cjk_count(text: str) -> int:
    return sum(1 for ch in text or "" if "\u4e00" <= ch <= "\u9fff")


def is_site_chrome(text: str) -> bool:
    return bool(SITE_CHROME.search(text or ""))


def is_good_para(text: str) -> bool:
    t = (text or "").strip()
    if not t or PARA_JUNK.search(t) or is_site_chrome(t):
        return False
    cjk = _cjk_count(t)
    if cjk < 18 or len(t) < 22:
        return False
    if cjk / max(len(t), 1) < 0.28:
        return False
    return True


def paras_from_chunk(chunk: str) -> list[str]:
    parts = re.split(
        r"</p>|</h[1-6]>|</figcaption>|</blockquote>|<br\s*/?>\s*<br\s*/?>|\n{2,}",
        chunk or "",
        flags=re.I,
    )
    out: list[str] = []
    for p in parts:
        t = to_hant(re.sub(r"\s+", " ", strip_tags(p)))
        if is_good_para(t):
            out.append(t)
    return out


def _ld_walk(obj) -> list[dict]:
    found: list[dict] = []
    stack = [obj]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            found.append(x)
            stack.extend(x.values())
        elif isinstance(x, list):
            stack.extend(x)
    return found


def strip_noise_html(html: str) -> str:
    html = re.sub(r"<script\b[^>]*>.*?</script>", "", html or "", flags=re.S | re.I)
    html = re.sub(r"<style\b[^>]*>.*?</style>", "", html, flags=re.S | re.I)
    html = re.split(r'id="recommended-article-stream"', html, maxsplit=1)[0]
    return html


def paras_match_title(title: str, paras: list[str]) -> list[str]:
    """Drop leading chrome and trailing related-news; keep the article body."""
    head = _norm_headline(title or "")
    if len(head) < 4 or not paras:
        return paras
    keys = {head[i : i + 2] for i in range(len(head) - 1)}
    kept: list[str] = []
    miss = 0
    for p in paras:
        pn = _norm_headline(p)
        grams = {pn[j : j + 2] for j in range(max(0, len(pn) - 1))}
        hit = len(keys & grams)
        long_p = _cjk_count(p) >= 28
        if hit >= 1 or (kept and long_p):
            kept.append(p)
            miss = 0
            continue
        if not kept:
            continue
        miss += 1
        if miss >= 2:
            break
    if kept:
        return kept
    # A list of unrelated headlines shares no title bigram and is not the story.
    # Real copy that simply doesn't repeat the headline is still kept.
    prose = [
        p
        for p in paras
        if p.count("。") >= 1 and _cjk_count(p) >= 36 and not is_site_chrome(p)
    ]
    return prose[:8]


def _blocks_from_html(chunk: str) -> list[str]:
    """Turn loose article text (not only <p>) into paragraphs, dropping chrome."""
    if not chunk:
        return []
    chunk = re.split(
        r'id=["\'](?:login-message-wrapper|next-article-wrapper|footer)',
        chunk,
        maxsplit=1,
    )[0]
    chunk = re.split(r"支持\s*EJ\s*Tech|如欲投稿", chunk, maxsplit=1, flags=re.I)[0]
    chunk = re.sub(r"<script\b[^>]*>.*?</script>", " ", chunk, flags=re.S | re.I)
    chunk = re.sub(r"</(p|div|h[1-6]|li|blockquote|figcaption|tr)>", "\n", chunk, flags=re.I)
    chunk = re.sub(r"<br\s*/?>", "\n", chunk, flags=re.I)
    out: list[str] = []
    for line in re.split(r"\n+", chunk):
        t = to_hant(re.sub(r"\s+", " ", strip_tags(line)).strip())
        t = re.sub(r"(?:\s*[.．…]){1,}\s*$", "", t).strip()
        if is_good_para(t):
            out.append(t)
    return out


def hkej_paragraphs(html: str) -> list[str]:
    """HKEJ article pages put the story in #article-detail-wrapper and the
    print calendar / other headlines in the footer. Never treat the footer as copy.
    """
    wrapper = inner_html_by_id(html or "", "article-detail-wrapper")
    paras = _blocks_from_html(wrapper)
    if paras:
        return paras[:24]
    for blob in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", html or "", re.S | re.I):
        try:
            obj = json.loads(blob)
        except Exception:
            continue
        for node in _ld_walk(obj):
            body = node.get("articleBody") or ""
            if isinstance(body, str) and _cjk_count(body) >= 24:
                got = _blocks_from_html(body) or paras_from_chunk(body)
                if got:
                    return got[:24]
    return []


def extract_paragraphs(html: str, url: str) -> list[str]:
    host = urllib.parse.urlparse(url).netloc.lower()
    inner = ""
    if "ejtech.ai" in host or host.endswith("ejtech.hkej.com"):
        inner = inner_html_by_id(html, "content-area")
        inner = re.split(r"支持\s*EJ\s*Tech|如欲投稿", inner, maxsplit=1, flags=re.I)[0]
    elif "hkej.com" in host:
        # Paywalled pages still include a short excerpt. Footer <p> tags are not the story.
        return hkej_paragraphs(html)
    elif "rthk.hk" in host:
        inner = inner_html_by_class(html, "itemFullText") or inner_html_by_class(html, "itemBody")
    elif "yahoo." in host:
        inner = inner_html_by_tag(html, "article") or inner_html_by_class(
            html, "module-article-body"
        ) or inner_html_by_class(html, "caas-body")
    elif "newmobilelife.com" in host or is_aihot_host(host) or "pcmarket.com.hk" in host:
        inner = extract_source_html(html, url)
    if not inner or len(strip_tags(inner)) < 80:
        for tok in ARTICLE_CLASS_TOKENS:
            chunk = inner_html_by_class(html, tok)
            if chunk and len(strip_tags(chunk)) > len(strip_tags(inner)):
                inner = chunk
    if not inner or len(strip_tags(inner)) < 80:
        art = inner_html_by_tag(html, "article")
        if art and len(strip_tags(art)) > len(strip_tags(inner)):
            inner = art
    if inner:
        inner = strip_noise_html(inner)
    paras = paras_from_chunk(inner) if inner else []
    if len(paras) < 2:
        for blob in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", html or "", re.S | re.I):
            try:
                obj = json.loads(blob)
            except Exception:
                continue
            for node in _ld_walk(obj):
                body = node.get("articleBody") or ""
                desc = node.get("description") or ""
                if isinstance(body, str) and _cjk_count(body) >= 24:
                    paras = paras_from_chunk(body) or [to_hant(re.sub(r"\s+", " ", body))]
                    break
                if isinstance(desc, str) and is_good_para(desc):
                    paras = [to_hant(re.sub(r"\s+", " ", desc))]
            if len(paras) >= 2:
                break
    if len(paras) < 2:
        m = re.search(
            r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)',
            html or "",
            re.I,
        ) or re.search(
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:description["\']',
            html or "",
            re.I,
        )
        if m:
            desc = to_hant(unescape(m.group(1)))
            if is_good_para(desc):
                paras = [desc]
    if len(paras) < 2:
        extras = []
        src = inner if inner else (html or "")
        for p in re.findall(r"<p\b[^>]*>(.*?)</p>", src, re.S | re.I):
            t = to_hant(re.sub(r"\s+", " ", strip_tags(p)))
            if is_good_para(t):
                extras.append(t)
            if len(extras) >= 24:
                break
        if len(extras) > len(paras):
            paras = extras
    return paras[:24]


def make_keypoints(*texts: str) -> list[str]:
    blob = "\n".join(t for t in texts if t)
    sents = re.split(r"(?<=[。！？])\s*", blob)
    out: list[str] = []
    seen: set[str] = set()
    for s in sents:
        s = re.sub(r"\s+", " ", s).strip("　 \n")
        if not s or PARA_JUNK.search(s):
            continue
        if "均有報道" in s or re.search(r"\.(com|net|tw|hk)\b", s, re.I):
            continue
        if s.count("、") >= 3 and "。" not in s:
            continue
        if _cjk_count(s) < 12 or len(s) < 16:
            continue
        if len(s) > 92:
            s = s[:90] + "…"
        key = s[:22]
        if key in seen:
            continue
        seen.add(key)
        out.append(to_hant(s))
        if len(out) >= 6:
            break
    return out


def fetch_article_bits(url: str) -> dict:
    if not is_article_url(url):
        return {"img": "", "paras": []}
    if url in _PAGE_CACHE:
        return _PAGE_CACHE[url]
    bits: dict = {"img": "", "paras": []}
    try:
        html = fetch_prefix(url, timeout=14, nbytes=2_000_000)
        img = parse_og_image(html, url) or first_img_in_html(html, url)
        bits["img"] = img if looks_like_photo(img) else ""
        bits["paras"] = extract_paragraphs(html, url)
    except Exception as e:
        print("article bits fail", url[:80], e)
    _PAGE_CACHE[url] = bits
    _IMG_CACHE[url] = bits["img"]
    return bits


_EJTECH_POSTS: list[dict] | None = None


def _without_kicker(title: str) -> str:
    """Drop a short section kicker such as 'Deel調查｜' or '惠普AI電腦｜'."""
    stripped = re.sub(r"^[^｜|]{1,16}[｜|]\s*", "", title or "").strip()
    return stripped or (title or "")


def titles_same_piece(a: str, b: str) -> bool:
    keys_a = {_norm_headline(a or ""), _norm_headline(_without_kicker(a or ""))}
    keys_b = {_norm_headline(b or ""), _norm_headline(_without_kicker(b or ""))}
    keys_a.discard("")
    keys_b.discard("")
    for x in keys_a:
        for y in keys_b:
            if len(x) >= 8 and len(y) >= 8 and (x in y or y in x):
                return True
            if headlines_similar(x, y) or same_story(x, y):
                return True
    return False


def ejtech_posts() -> list[dict]:
    """Recent EJ Tech posts. HKEJ often paywalls the same CEO AI piece."""
    global _EJTECH_POSTS
    if _EJTECH_POSTS is not None:
        return _EJTECH_POSTS
    _EJTECH_POSTS = []
    try:
        raw = fetch(
            "https://www.ejtech.ai/wp-json/wp/v2/posts?per_page=20&_fields=link,title,content",
            timeout=15,
        )
        rows = json.loads(raw)
    except Exception as e:
        print("ejtech list fail", e)
        return _EJTECH_POSTS
    for row in rows if isinstance(rows, list) else []:
        title = row.get("title") or {}
        if isinstance(title, dict):
            title = title.get("rendered") or ""
        content = row.get("content") or {}
        if isinstance(content, dict):
            content = content.get("rendered") or ""
        title = to_hant(unescape(strip_tags(str(title))))
        html = re.split(r"支持\s*EJ\s*Tech|如欲投稿", str(content), maxsplit=1, flags=re.I)[0]
        paras = [p for p in paras_from_chunk(html) if not is_site_chrome(p)]
        if title and paras:
            _EJTECH_POSTS.append({"title": title, "url": row.get("link") or "", "paras": paras})
    return _EJTECH_POSTS


def ejtech_match(title: str) -> dict | None:
    best: dict | None = None
    best_score = 0
    for post in ejtech_posts():
        if not titles_same_piece(title, post.get("title") or ""):
            continue
        paras = paras_match_title(title, post.get("paras") or []) or list(post.get("paras") or [])
        score = sum(_cjk_count(p) for p in paras)
        if score > best_score:
            best = {"title": post.get("title") or "", "url": post.get("url") or "", "paras": paras}
            best_score = score
    return best


def fill_item_copy(item: dict, extra_urls: list[str] | None = None) -> None:
    urls: list[str] = []
    for u in list(extra_urls or []) + [item.get("sourceUrl") or ""]:
        if is_google_news(u):
            u = unwrap_url(u)
        if u and is_article_url(u) and u not in urls:
            urls.append(u)
    best: list[str] = []
    best_score = 0
    for u in urls[:8]:
        bits = fetch_article_bits(u)
        time.sleep(0.06)
        paras = bits.get("paras") or []
        score = sum(_cjk_count(p) for p in paras)
        if score > best_score:
            best = paras
            best_score = score
            if bits.get("img") and not looks_like_photo(item.get("img") or ""):
                item["img"] = bits["img"]
    title = item.get("title") or ""
    if best:
        matched = paras_match_title(title, best)
        if matched:
            best = matched
            best_score = sum(_cjk_count(p) for p in best)
        else:
            best = []
            best_score = 0
    hkejish = any("hkej.com" in urllib.parse.urlparse(u).netloc.lower() for u in urls)
    if hkejish:
        alt = ejtech_match(title)
        alt_paras = (alt or {}).get("paras") or []
        alt_score = sum(_cjk_count(p) for p in alt_paras)
        if alt and alt_score > best_score + 40:
            best = alt_paras
            best_score = alt_score
            url = alt.get("url") or ""
            if url:
                rel = item.setdefault("related", [])
                if isinstance(rel, list) and not any(
                    isinstance(r, dict) and r.get("url") == url for r in rel
                ):
                    rel.append({"title": alt.get("title") or title, "url": url, "source": "EJ Tech"})
    if best and (best_score >= 80 or (hkejish and best_score >= 36)):
        item["_paras"] = best[:24]
        lead = best[0]
        if len(best) > 1:
            lead = best[0] + best[1]
        cur = item.get("summary") or ""
        # A headline restated with the site name is not a lead.
        thin = cur.count("。") == 0 and _cjk_count(cur) < 36
        off = (
            not cur
            or thin
            or is_dump_summary(cur)
            or "均有報道" in cur
            or is_site_chrome(cur)
            or not paras_match_title(title, [cur])
        )
        if off:
            item["summary"] = to_hant(lead[:420])
        item["keypoints"] = make_keypoints(*best)
        return
    cur = item.get("summary") or ""
    if is_dump_summary(cur) or "均有報道" in cur or is_site_chrome(cur):
        item["keypoints"] = []
        if is_site_chrome(cur):
            item["summary"] = ""
        return
    kps = make_keypoints(cur)
    if kps:
        item["keypoints"] = kps
    elif item.get("keypoints") and all(len(k) < 24 and "。" not in k for k in item["keypoints"]):
        item["keypoints"] = []


def can_extract(url: str) -> bool:
    host = urllib.parse.urlparse(url).netloc.lower()
    return (
        "newmobilelife.com" in host
        or is_aihot_host(host)
        or "pcmarket.com.hk" in host
    )


def is_stub(body: str) -> bool:
    if not body:
        return True
    return any(s in body for s in STUB_MARKERS)


def source_notice(source_name: str) -> str:
    name = (source_name or "第三方媒體").replace("<", "")
    return f'<div class="notice">內容機器翻譯自第三方媒體（{name}），僅供參考，以原文為準。</div>'


def fetch_article_body(url: str, source_name: str) -> str:
    try:
        page = fetch(url, timeout=20)
    except Exception as e:
        print("article fetch fail", url, e)
        return ""
    raw = sanitize_body(extract_source_html(page, url))
    raw = normalize_territory(to_hant(raw))
    og = parse_og_image(page, url) or first_img_in_html(page, url)
    if og and og not in raw:
        raw = f'<p><img src="{escape(og, True)}" alt=""></p>' + raw
    if len(strip_tags(raw)) < MIN_BODY_CHARS:
        return ""
    return source_notice(zh_source(source_name)) + raw


def is_aihot_host(host: str) -> bool:
    host = (host or "").lower()
    return host == "aihot.news" or host.endswith(".aihot.news") or "aihot.virxact.com" in host


def unwrap_aihot_img(html: str) -> str:
    """AI HOT rewrites article images through /api/img-proxy?u=..."""

    def repl(m: re.Match) -> str:
        q = urllib.parse.parse_qs(unescape(m.group(1)))
        dest = (q.get("u") or [""])[0]
        return dest if dest.startswith("http") else m.group(0)

    return re.sub(r"/api/img-proxy\?([^\"'\s>]+)", repl, html or "")


def aihot_item_url(item: dict) -> str:
    if item.get("itemUrl"):
        return item["itemUrl"]
    aid = item.get("articleId") or ""
    if aid:
        return f"{AIHOT_BASE}/items/{aid}"
    return ""


def fetch_aihot_item_body(item: dict) -> str:
    """Build reader HTML from the AI HOT item page (导读 / 推荐理由 / 译文正文)."""
    item_url = aihot_item_url(item)
    page = ""
    if item_url:
        try:
            page = fetch(item_url, timeout=20)
        except Exception as e:
            print("aihot item fail", item_url, e)
    chunks: list[str] = []
    lead = inner_html_by_class(page, "m-detail-summary-text") or inner_html_by_class(
        page, "dt-summary-text"
    )
    if lead and strip_tags(lead).strip():
        chunks.append("<h3>AI 導讀</h3>" + sanitize_body(f"<p>{lead}</p>"))
    reason = inner_html_by_class(page, "m-detail-reason-text")
    if reason and strip_tags(reason).strip():
        chunks.append("<h3>推薦理由</h3>" + sanitize_body(f"<p>{reason}</p>"))
    article = inner_html_by_class(page, "m-detail-html")
    if article and not re.search(r"仅提供摘要|僅提供摘要", article):
        raw = sanitize_body(article)
        if len(strip_tags(raw)) >= MIN_BODY_CHARS:
            chunks.append("<h3>正文</h3>" + raw)
    if not chunks:
        prose = unwrap_aihot_img(inner_html_by_class(page, "prose"))
        if prose and len(strip_tags(prose)) >= MIN_BODY_CHARS:
            chunks.append("<h3>正文</h3>" + sanitize_body(prose))
    html = normalize_territory(to_hant("".join(chunks)))
    if len(strip_tags(html)) < 40:
        sum_ = (item.get("summary") or item.get("embedded") or "").strip()
        if sum_:
            html = f"<h3>重點內容</h3><p>{escape(to_hant(sum_))}</p>"
        else:
            return ""
    orig = item.get("sourceUrl") or item_url
    notice = source_notice(zh_source(item.get("sourceName") or "AIHOT"))
    cover = item.get("img") or parse_og_image(page, item_url)
    hero = f'<p><img src="{escape(cover, True)}" alt=""></p>' if cover else ""
    link = (
        f'<p><a href="{escape(orig, True)}" target="_blank" rel="noopener noreferrer">'
        f"查看原文 ↗</a></p>"
        if orig
        else ""
    )
    return notice + hero + html + link


def latest_board_start(today: date) -> date:
    """First date that stays on 最新. Anything older goes to 舊聞.

    The hourly GitHub Action often actually runs only a few times a day.
    Archiving everything before calendar-today then leaves the dawn edition
    on the homepage, and stories published after that run never appear on
    最新: the next run files them straight into 舊聞. Keeping yesterday
    covers that gap.
    """
    return today - timedelta(days=1)


# Rolling keep-from date for this rebuild. Set from the Hong Kong run date.
NEWS_KEEP_FROM: date | None = None
ARTICLE_DATES_NAME = "article-dates.json"
_FULL_DATE_RES = (
    re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)"),
    re.compile(r"(?<!\d)(20\d{2})/(\d{1,2})/(\d{1,2})(?!\d)"),
    re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)"),
)
_MONTH_RES = (
    re.compile(r"(?<!\d)(20\d{2})-(\d{2})(?!\d)"),
    re.compile(r"(?<!\d)(20\d{2})/(\d{2})(?!\d)"),
)
_SOURCE_URL_RE = re.compile(
    r'<p><a href="(https?://[^"]+)"[^>]*>查看原文',
    re.I,
)
_HTTP_URL_RE = re.compile(r"https?://[^\"'\s>]+")


def news_keep_from(today: date) -> date:
    """Same calendar day one month earlier, clamped to a shorter month's last day.

    On 2026-12-21 this is 2026-11-21. On 2026-03-31 this is 2026-02-28
    (2026-02-29 in a leap year). News dated on the keep-from day stays.
    """
    year, month = today.year, today.month - 1
    if month == 0:
        year -= 1
        month = 12
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(today.day, last_day))


def current_keep_from() -> date:
    if NEWS_KEEP_FROM is not None:
        return NEWS_KEEP_FROM
    return news_keep_from(datetime.now(TZ).date())


def item_news_date(it: dict) -> date | None:
    raw = (it.get("isoDate") or "")[:10]
    try:
        return date.fromisoformat(raw)
    except Exception:
        return None


def news_within_keep(it: dict) -> bool:
    """Undated cards (熱門優惠) stay. Dated news before the cutoff is dropped."""
    day = item_news_date(it)
    return day is None or day >= current_keep_from()


def drop_stored_articles(
    article_ids: set[str],
    keep_ids: set[str],
    articles: dict,
    dates: dict[str, str] | None = None,
) -> None:
    for aid in article_ids:
        if not aid or aid in keep_ids:
            continue
        articles.pop(aid, None)
        if dates is not None:
            dates.pop(aid, None)
        path = ROOT / "articles" / f"{aid}.html"
        if path.exists():
            path.unlink()


def _valid_ymd(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def exact_date_from_text(text: str) -> date | None:
    raw = urllib.parse.unquote(text or "")
    for cre in _FULL_DATE_RES:
        match = cre.search(raw)
        if not match:
            continue
        found = _valid_ymd(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if found:
            return found
    return None


def month_end_from_text(text: str) -> date | None:
    raw = urllib.parse.unquote(text or "")
    for cre in _MONTH_RES:
        match = cre.search(raw)
        if not match:
            continue
        year, month = int(match.group(1)), int(match.group(2))
        if not 1 <= month <= 12:
            continue
        last_day = calendar.monthrange(year, month)[1]
        return date(year, month, last_day)
    return None


def recover_article_news_date(aid: str, body: str) -> date | None:
    """Best-effort news date for a stored body that is no longer on a card.

    Prefer a full date on the source URL. A year-month only (common in image
    paths) is treated as that month's last day so last-month news is kept.
    """
    html = ""
    path = ROOT / "articles" / f"{aid}.html"
    if path.exists():
        html = path.read_text(encoding="utf-8", errors="replace")
    source = ""
    match = _SOURCE_URL_RE.search(html)
    if match:
        source = match.group(1)
        found = exact_date_from_text(source)
        if found:
            return found
    blobs = [source, html, body or ""]
    for blob in blobs:
        for url in _HTTP_URL_RE.findall(blob or ""):
            found = exact_date_from_text(url)
            if found:
                return found
    month_ends: list[date] = []
    for blob in blobs:
        for url in _HTTP_URL_RE.findall(blob or ""):
            found = month_end_from_text(url)
            if found:
                month_ends.append(found)
        found = month_end_from_text(blob or "")
        if found:
            month_ends.append(found)
    if month_ends:
        return max(month_ends)
    return None


def article_dates_path() -> Path:
    return ROOT / ARTICLE_DATES_NAME


def load_article_dates() -> dict[str, str]:
    path = article_dates_path()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for aid, value in raw.items():
        if not aid or not isinstance(value, str):
            continue
        try:
            date.fromisoformat(value[:10])
        except Exception:
            continue
        out[str(aid)] = value[:10]
    return out


def save_article_dates(dates: dict[str, str]) -> None:
    article_dates_path().write_text(
        json.dumps(dates, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n",
        encoding="utf-8",
    )


def remember_item_date(it: dict, dates: dict[str, str]) -> None:
    aid = it.get("articleId") or ""
    day = item_news_date(it)
    if aid and day:
        dates[aid] = day.isoformat()


def remember_data_dates(data: dict, dates: dict[str, str]) -> None:
    for sec in data.get("sections") or []:
        for it in sec.get("items") or []:
            remember_item_date(it, dates)
    for it in data.get("old") or []:
        remember_item_date(it, dates)


def drop_unlinked_old_articles(
    articles: dict,
    keep_ids: set[str],
    dates: dict[str, str],
    keep_from: date,
) -> int:
    """Drop unlinked bodies that belong to news older than one month.

    Bodies still linked from a kept card stay, even if a leftover copy exists
    under another id. Undated leftovers stay so last-month news is not removed
    just because a date could not be recovered.
    """
    html_dir = ROOT / "articles"
    candidates = set(articles)
    if html_dir.exists():
        candidates.update(path.stem for path in html_dir.glob("*.html"))
    dropped = 0
    for aid in candidates:
        if not aid or aid in keep_ids:
            continue
        day = None
        raw = dates.get(aid) or ""
        try:
            day = date.fromisoformat(raw[:10]) if raw else None
        except Exception:
            day = None
        if day is None:
            day = recover_article_news_date(aid, articles.get(aid) or "")
            if day:
                dates[aid] = day.isoformat()
        if day is None or day >= keep_from:
            continue
        articles.pop(aid, None)
        dates.pop(aid, None)
        path = html_dir / f"{aid}.html"
        if path.exists():
            path.unlink()
        dropped += 1
    return dropped


def zh_date(d: date) -> str:
    return f"{d.month}月{d.day}日 周{WEEK[d.weekday()]}"


def zh_long(d: date, hm: str) -> str:
    return f"{d.year}年{d.month}月{d.day}日 周{WEEK[d.weekday()]} {hm}（北京時間）"


def slug_from_url(url: str) -> str:
    part = urllib.parse.unquote(urllib.parse.urlparse(url).path.rstrip("/").split("/")[-1] or "item")
    part = re.sub(r"[^a-zA-Z0-9\-]+", "-", part).strip("-").lower()
    return (part or "item")[:80]


def _aihot_card(
    lab: str,
    iso: str,
    d: date,
    title: str,
    summary: str,
    source_name: str,
    source_url: str,
    aid: str,
    img: str,
    item_url: str = "",
) -> dict:
    show = AIHOT_SHOW.get(lab, to_hant(lab))
    return {
        "title": title,
        "summary": summary,
        "sourceName": source_name,
        "sourceUrl": source_url,
        "itemUrl": item_url,
        "img": img,
        "imgKind": "og" if img else "",
        "imgCreator": "",
        "imgLicense": "",
        "imgSource": source_url if img else "",
        "ci": CI[lab],
        "kind": "aihot",
        "isoDate": iso,
        "_sec_label": show,
        "date": zh_date(d),
        "articleId": aid,
        "articleUrl": f"articles/{aid}.html",
        "embedded": summary,
    }


def parse_aihot_report_stories(html: str, iso: str) -> dict[str, list[dict]]:
    """Current AI HOT daily markup (report-story cards)."""
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    d = date.fromisoformat(iso)
    for block in re.findall(
        r'<article class="report-story"[^>]*>(.*?)</article>', html or "", re.S
    ):
        lab_m = re.search(r'class="report-story-meta"[^>]*>\s*<span>([^<]+)</span>', block)
        tm = re.search(
            r'class="report-story-title"[^>]*>\s*<a href="([^"]+)">(.*?)</a>',
            block,
            re.S,
        )
        if not lab_m or not tm:
            continue
        lab = lab_m.group(1).strip()
        if lab not in out:
            continue
        href, title = tm.group(1), to_hant(strip_tags(tm.group(2)))
        item_url = (AIHOT_BASE + href) if href.startswith("/") else href
        orig = re.search(
            r'class="report-story-sources"[^>]*>\s*<a href="(https?://[^"]+)"',
            block,
        )
        source_url = orig.group(1) if orig else item_url
        src_m = re.search(r'class="report-source-name"[^>]*>([^<]+)', block)
        source_name = zh_source(src_m.group(1) if src_m else "AIHOT")
        sm = re.search(r'class="report-story-summary"[^>]*>(.*?)</p>', block, re.S)
        summary = to_hant(strip_tags(sm.group(1))[:400] if sm else "")
        aid_m = re.search(r"/items/([^/?#]+)", href)
        aid = slug_from_url(aid_m.group(1) if aid_m else item_url)
        img = rss_image(block) or first_img_in_html(block, AIHOT_BASE)
        if img.startswith("data:"):
            img = ""
        out[lab].append(
            _aihot_card(
                lab, iso, d, title, summary, source_name, source_url, aid, img, item_url
            )
        )
    return out


def parse_aihot_legacy(html: str, iso: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    d = date.fromisoformat(iso)
    for p in re.split(r'<section class="daily-section', html)[1:]:
        lab_m = re.search(r'daily-section-title">([^<]+)', p)
        if not lab_m:
            continue
        lab = lab_m.group(1).strip()
        if lab not in out:
            continue
        for block in re.findall(r'<article class="daily-article[^"]*">(.*?)</article>', p, re.S):
            tm = re.search(r'daily-article-title[^>]*>\s*<a href="([^"]+)">(.*?)</a>', block, re.S)
            if not tm:
                continue
            href, title = tm.group(1), to_hant(strip_tags(tm.group(2)))
            src_bits = re.findall(r"<span[^>]*>(.*?)</span>", block, re.S)
            source_name = zh_source(strip_tags(src_bits[-1]) if src_bits else "AIHOT")
            sm = re.search(r'daily-article-summary[^>]*>(.*?)</p>', block, re.S)
            summary = to_hant(strip_tags(sm.group(1))[:400] if sm else "")
            source_url = (AIHOT_BASE + href) if href.startswith("/") else href
            aid = slug_from_url(source_url)
            img = rss_image(block) or first_img_in_html(block, AIHOT_BASE)
            out[lab].append(
                _aihot_card(lab, iso, d, title, summary, source_name, source_url, aid, img, source_url)
            )
    return out


def _aihot_abs(href: str) -> str:
    href = (href or "").strip()
    if href.startswith("http"):
        return href
    if href.startswith("/"):
        return AIHOT_BASE + href
    return href


def _parse_aihot_cards(chunk: str) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = []
    blocks = re.findall(r"<article\b[^>]*>(.*?)</article>", chunk or "", re.S)
    if not blocks:
        blocks = [chunk or ""]
    for block in blocks:
        tm = re.search(
            r'<h[23]\b[^>]*>\s*<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            block,
            re.S,
        )
        if not tm:
            tm = re.search(
                r'<a\b[^>]*href="([^"]*/items/[^"]+)"[^>]*>(.*?)</a>',
                block,
                re.S,
            )
        if not tm:
            continue
        title = to_hant(re.sub(r"\s+", " ", strip_tags(tm.group(2))).strip())
        if not title:
            continue
        item_url = _aihot_abs(tm.group(1))
        orig = re.search(r'href="(https?://[^"]+)"[^>]*>\s*原文', block)
        source_url = orig.group(1) if orig else item_url
        src = re.search(r'<span class="truncate">([^<]+)</span>', block)
        source_name = zh_source(src.group(1) if src else "AIHOT")
        sm = re.search(r'<p class="[^"]*line-clamp[^"]*"[^>]*>(.*?)</p>', block, re.S)
        summary = to_hant(strip_tags(sm.group(1))[:400] if sm else "")
        rows.append((title, summary, source_name, source_url, item_url))
    return rows


def _parse_aihot_flash(chunk: str) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = []
    ul = re.search(r"<ul\b[^>]*>(.*?)</ul>", chunk or "", re.S)
    body = ul.group(1) if ul else (chunk or "")
    for li in re.findall(r"<li\b[^>]*>(.*?)</li>", body, re.S):
        tm = re.search(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', li, re.S)
        if not tm or "/items/" not in tm.group(1):
            continue
        title = to_hant(re.sub(r"\s+", " ", strip_tags(tm.group(2))).strip())
        if not title:
            continue
        item_url = _aihot_abs(tm.group(1))
        src = re.search(r'<span class="[^"]*text-ink-4[^"]*"[^>]*>([^<]+)</span>', li)
        source_name = zh_source(strip_tags(src.group(1)) if src else "AIHOT")
        rows.append((title, "", source_name, item_url, item_url))
    return rows


def parse_aihot_current(html: str, iso: str) -> dict[str, list[dict]]:
    """AI HOT daily layout after the report-story cards were replaced."""
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    if not any(f'id="{sid}"' in (html or "") for sid in AIHOT_SECTION_IDS):
        return out
    d = date.fromisoformat(iso)
    for sid, lab in AIHOT_SECTION_IDS.items():
        if lab not in out:
            continue
        chunk = inner_html_by_id(html, sid)
        if not chunk:
            continue
        parsed = (
            _parse_aihot_flash(chunk)
            if sid == "s-flash"
            else _parse_aihot_cards(chunk)
        )
        if not parsed:
            parsed = _parse_aihot_item_links(chunk)
        for title, summary, source_name, source_url, item_url in parsed:
            aid_m = re.search(r"/items/([^/?#]+)", item_url)
            aid = slug_from_url(aid_m.group(1) if aid_m else item_url)
            out[lab].append(
                _aihot_card(
                    lab, iso, d, title, summary, source_name, source_url, aid, "", item_url
                )
            )
    return out


def _aihot_count(parsed: dict[str, list[dict]]) -> int:
    return sum(len(v) for v in parsed.values())


def _aihot_seen(parsed: dict[str, list[dict]]) -> set[str]:
    seen: set[str] = set()
    for items in parsed.values():
        for it in items:
            for key in (it.get("articleId"), it.get("itemUrl"), it.get("sourceUrl")):
                if key:
                    seen.add(str(key))
    return seen


def merge_aihot(dst: dict[str, list[dict]], src: dict[str, list[dict]]) -> dict[str, list[dict]]:
    seen = _aihot_seen(dst)
    for lab, items in src.items():
        if lab not in dst:
            continue
        for it in items:
            keys = [str(k) for k in (it.get("articleId"), it.get("itemUrl"), it.get("sourceUrl")) if k]
            if any(k in seen for k in keys):
                continue
            dst[lab].append(it)
            seen.update(keys)
    return dst


def _aihot_card_from_link(
    lab: str,
    iso: str,
    title: str,
    summary: str,
    source_name: str,
    source_url: str,
    item_url: str,
) -> dict:
    d = date.fromisoformat(iso)
    aid_m = re.search(r"/items/([^/?#]+)", item_url)
    aid = slug_from_url(aid_m.group(1) if aid_m else item_url)
    return _aihot_card(
        lab,
        iso,
        d,
        to_hant(title),
        to_hant(summary)[:400],
        zh_source(source_name or "AIHOT"),
        source_url or item_url,
        aid,
        "",
        item_url,
    )


def _parse_aihot_item_links(chunk: str) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = []
    seen: set[str] = set()
    for href, inner in re.findall(
        r'<a\b[^>]*href="([^"]*/items/[^"]+)"[^>]*>(.*?)</a>',
        chunk or "",
        re.S,
    ):
        title = to_hant(re.sub(r"\s+", " ", strip_tags(inner)).strip())
        item_url = _aihot_abs(href)
        if not title or item_url in seen:
            continue
        seen.add(item_url)
        rows.append((title, "", "AIHOT", item_url, item_url))
    return rows


def parse_aihot_links(html: str, iso: str) -> dict[str, list[dict]]:
    """Collect /items/ links when section markup is missing or incomplete."""
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    for title, summary, source_name, source_url, item_url in _parse_aihot_item_links(html):
        out["快讯"].append(
            _aihot_card_from_link(
                "快讯", iso, title, summary, source_name, source_url, item_url
            )
        )
    return out


def parse_aihot_agent_daily(text: str, iso: str) -> dict[str, list[dict]]:
    """Parse the AI HOT agent daily markdown, which does not depend on page HTML."""
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    lab = ""
    pending: dict | None = None

    def flush() -> None:
        nonlocal pending
        if pending and lab in out:
            out[lab].append(pending)
        pending = None

    for raw in (text or "").splitlines():
        line = raw.strip()
        heading = re.match(r"【([^】]+)】", line)
        if heading:
            flush()
            lab = AIHOT_SECTION_ALIASES.get(heading.group(1).strip(), "")
            continue
        if line.startswith("［") or line.startswith("[AIHOT") or line.startswith("## "):
            flush()
            lab = ""
            continue
        if not lab:
            continue
        item_m = re.match(
            r"(?:\d+\.|-)\s+(?:\d{2}-\d{2}\s+\d{2}:\d{2}\s+·\s+)?\[([^\]]+)\]\((https://[^)]+/items/[^)]+)\)(?:\s+·\s+(.+))?",
            line,
        )
        related_m = re.match(
            r"-\s*相关：\[([^\]]+)\]\((https://[^)]+/items/[^)]+)\)",
            line,
        )
        if item_m or related_m:
            flush()
            m = item_m or related_m
            title, item_url = m.group(1).strip(), m.group(2).strip()
            source = "AIHOT"
            if item_m and item_m.group(3):
                source = item_m.group(3).split("·")[0].strip() or "AIHOT"
            pending = _aihot_card_from_link(lab, iso, title, "", source, item_url, item_url)
            continue
        if pending and line and not line.startswith("跟进"):
            extra = to_hant(line)
            if extra:
                pending["summary"] = ((pending.get("summary") or "") + " " + extra).strip()[:400]
                pending["embedded"] = pending["summary"]
    flush()
    return out


def parse_aihot_daily_rss(xml: str, iso: str) -> dict[str, list[dict]]:
    """Daily RSS descriptions list the same sections as HTML, without page layout."""
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    want = f"/daily/{iso}"
    for block in re.findall(r"<item\b[^>]*>(.*?)</item>", xml or "", re.S | re.I):
        link = _rss_text(block, "link")
        if want not in (link or ""):
            continue
        desc = unescape(_rss_text(block, "description") or "")
        lab = ""
        for part in re.split(r"(<strong>[^<]+</strong>)", desc):
            heading = re.match(r"<strong>([^<]+)</strong>", part or "")
            if heading:
                lab = AIHOT_SECTION_ALIASES.get(heading.group(1).strip(), "")
                continue
            if not lab:
                continue
            for href, inner in re.findall(
                r'<a\b[^>]*href="(https://[^"]+/items/[^"]+)"[^>]*>(.*?)</a>',
                part,
                re.S,
            ):
                title = to_hant(re.sub(r"\s+", " ", strip_tags(inner)).strip())
                if not title:
                    continue
                out[lab].append(
                    _aihot_card_from_link(lab, iso, title, "", "AIHOT", href, href)
                )
        break
    return out


def parse_aihot_selected_feed(xml: str, today: date) -> dict[str, list[dict]]:
    """Selected-feed items cover stories published after the 08:00 daily."""
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    start = latest_board_start(today)
    for block in re.findall(r"<item\b[^>]*>(.*?)</item>", xml or "", re.S | re.I):
        title = clean_headline(to_hant(_rss_text(block, "title")))
        link = _rss_text(block, "link")
        if not title or "/items/" not in (link or ""):
            continue
        pd = _rss_text(block, "pubDate")
        day = today
        iso = today.isoformat()
        if pd:
            try:
                raw_dt = parsedate_to_datetime(pd)
                if raw_dt.tzinfo is None:
                    raw_dt = raw_dt.replace(tzinfo=timezone.utc)
                day = raw_dt.astimezone(TZ).date()
                iso = day.isoformat()
            except Exception:
                pass
        if day < start:
            continue
        cat = _rss_text(block, "category")
        lab = AIHOT_FEED_CATS.get(cat, "快讯")
        desc = unescape(_rss_text(block, "description") or "")
        orig = re.search(r'href="(https?://[^"]+)"[^>]*>\s*阅读原文', desc)
        source_url = orig.group(1) if orig else link
        summary = to_hant(re.sub(r"\s+", " ", strip_tags(desc))[:400])
        source_name = "AIHOT"
        author = _rss_text(block, "author")
        if author and "(" in author:
            source_name = author.split("(", 1)[-1].rstrip(")") or "AIHOT"
        out[lab].append(
            _aihot_card_from_link(lab, iso, title, summary, source_name, source_url, link)
        )
    return out


def parse_aihot(html: str, iso: str) -> dict[str, list[dict]]:
    current = parse_aihot_current(html, iso)
    stories = parse_aihot_report_stories(html, iso)
    legacy = parse_aihot_legacy(html, iso)
    links = parse_aihot_links(html, iso)
    best = current
    for cand in (stories, legacy, links):
        if _aihot_count(cand) > _aihot_count(best):
            best = cand
    if _aihot_count(best) == 0:
        return best
    # Keep sectioned cards, then fill any /items/ the section parser missed.
    merged = {k: list(v) for k, v in best.items()}
    merge_aihot(merged, links)
    return merged


def fetch_aihot_day(iso: str) -> dict[str, list[dict]]:
    """Load one AI HOT daily from API, RSS, then HTML hosts."""
    empty = {k: [] for k in AIHOT_LABELS}
    for host in AIHOT_HOSTS:
        try:
            text = fetch(f"{host}/api/v1/agent/daily/{iso}", timeout=25)
            parsed = parse_aihot_agent_daily(text, iso)
            if _aihot_count(parsed):
                print("aihot api", host, iso, _aihot_count(parsed))
                return parsed
        except Exception as e:
            print("aihot api fail", host, iso, e)
    try:
        xml = fetch(f"{AIHOT_BASE}/feed/daily.xml", timeout=25)
        parsed = parse_aihot_daily_rss(xml, iso)
        if _aihot_count(parsed):
            print("aihot daily rss", iso, _aihot_count(parsed))
            return parsed
    except Exception as e:
        print("aihot daily rss fail", e)
    for host in AIHOT_HOSTS:
        try:
            html = fetch(f"{host}/daily/{iso}", timeout=25)
            parsed = parse_aihot(html, iso)
            if _aihot_count(parsed):
                print("aihot html", host, iso, _aihot_count(parsed))
                return parsed
        except Exception as e:
            print("aihot html fail", host, iso, e)
    return empty


def load_aihot(today: date) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    days = [today, latest_board_start(today)]
    for day in days:
        merge_aihot(out, fetch_aihot_day(day.isoformat()))
    try:
        xml = fetch(f"{AIHOT_BASE}/feed.xml", timeout=25)
        extra = parse_aihot_selected_feed(xml, today)
        before = _aihot_count(out)
        merge_aihot(out, extra)
        print("aihot selected feed extra", _aihot_count(out) - before)
    except Exception as e:
        print("aihot selected feed fail", e)
    return out


def aihot_from_existing(data: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {k: [] for k in AIHOT_LABELS}
    aliases = {}
    for k, v in AIHOT_SHOW.items():
        aliases[k] = k
        aliases[v] = k
    for sec in data.get("sections") or []:
        if sec.get("kind") != "aihot":
            continue
        lab = aliases.get(sec.get("label") or "")
        if lab:
            out[lab] = list(sec.get("items") or [])
    return out


def clean_pcm_summary(text: str) -> str:
    text = to_hant(re.sub(r"\s+", " ", strip_tags(text or "")).strip())
    text = PCM_FOOTER.sub("", text).strip()
    return text[:280]


def parse_pcm_feed(xml: str, today: date) -> list[dict]:
    items: list[dict] = []
    for block in re.findall(r"<item\b[^>]*>(.*?)</item>", xml or "", re.S | re.I):
        title = clean_headline(to_hant(_rss_text(block, "title")))
        link = _rss_text(block, "link")
        if not title or not link or "pcmarket.com.hk" not in link:
            continue
        desc = _rss_text(block, "description") or _rss_text(block, "content:encoded")
        summary = clean_pcm_summary(desc)
        if is_dump_summary(summary):
            summary = ""
        pd = _rss_text(block, "pubDate") or _rss_text(block, "dc:date")
        d = today
        iso = today.isoformat()
        if pd:
            try:
                raw_dt = parsedate_to_datetime(pd)
                if raw_dt.tzinfo is None:
                    raw_dt = raw_dt.replace(tzinfo=TZ)
                d = raw_dt.astimezone(TZ).date()
                iso = d.isoformat()
            except Exception:
                try:
                    d = datetime.fromisoformat(pd.replace("Z", "+00:00")).astimezone(TZ).date()
                    iso = d.isoformat()
                except Exception:
                    pass
        img = rss_image(block) or rss_image(desc)
        if img:
            img = upgrade_wp_img(img)
        aid = slug_from_url(link)
        items.append(
            {
                "title": title,
                "summary": summary,
                "sourceName": "PCM",
                "sourceUrl": link,
                "img": img,
                "imgKind": "og" if img else "",
                "imgCreator": "",
                "imgLicense": "",
                "imgSource": link if img else "",
                "date": zh_date(d),
                "isoDate": iso,
                "ci": CI[PCM_LABEL],
                "kind": "pcm",
                "isNew": iso == today.isoformat(),
                "_sec_label": PCM_LABEL,
                "articleId": aid,
                "articleUrl": f"articles/{aid}.html",
                "embedded": summary,
            }
        )
    return items


def pcm_feed_path(url: str) -> str:
    return url.split("pcmarket.com.hk")[-1] or "/"


def fetch_pcm_feed(url: str, today: date, timeout: int) -> list[dict]:
    xml = fetch(url, timeout=timeout)
    return parse_pcm_feed(xml, today)


def pcm_item_in_latest_window(it: dict, today: date) -> bool:
    day = item_news_date(it)
    return day is not None and day >= latest_board_start(today) and news_within_keep(it)


def is_pcm_item(it: dict) -> bool:
    return (
        it.get("kind") == "pcm"
        or (it.get("board") or "") == PCM_LABEL
        or (it.get("_sec_label") or "") == PCM_LABEL
        or "pcmarket.com.hk" in (it.get("sourceUrl") or "")
    )


def pcm_from_existing(data: dict, today: date) -> list[dict]:
    """Keep previously published PCM cards that are still yesterday or today.

    A live parse can succeed with only older reviews after the main PCM feeds
    time out. Those reviews sit outside the latest window, so treating that
    parse as success would drop yesterday's PCM board. Restore cards from the
    last 最新 PCM section and from 舊聞 items still dated yesterday or today.
    """
    items: list[dict] = []
    seen: set[str] = set()

    def take(it: dict) -> None:
        rec = dict(it)
        hantify_item(rec)
        url = rec.get("sourceUrl") or ""
        if url and url in seen:
            return
        if not pcm_item_in_latest_window(rec, today):
            return
        if url:
            seen.add(url)
        rec["board"] = PCM_LABEL
        rec["ci"] = CI[PCM_LABEL]
        rec["kind"] = "pcm"
        rec["_sec_label"] = PCM_LABEL
        items.append(rec)

    for sec in data.get("sections") or []:
        if sec.get("kind") != "pcm" and (sec.get("label") or "") != PCM_LABEL:
            continue
        for it in sec.get("items") or []:
            take(it)
    for it in data.get("old") or []:
        if is_pcm_item(it):
            take(it)
    items.sort(key=lambda x: x.get("isoDate") or "", reverse=True)
    return items[:PCM_MAX]


def build_pcm_items(today: date) -> list[dict]:
    raw: list[dict] = []
    failed: list[str] = []
    for url in PCM_FEEDS:
        try:
            got = fetch_pcm_feed(url, today, timeout=20)
            print("pcm", pcm_feed_path(url), len(got))
            raw.extend(got)
            time.sleep(0.08)
        except Exception as e:
            print("pcm fetch fail", url, e)
            failed.append(url)
    if failed:
        print("pcm retry", len(failed), "feeds")
        for url in failed:
            try:
                time.sleep(1.2)
                got = fetch_pcm_feed(url, today, timeout=40)
                print("pcm retry", pcm_feed_path(url), len(got))
                raw.extend(got)
            except Exception as e:
                print("pcm retry fail", url, e)
    uniq: list[dict] = []
    seen: set[str] = set()
    for it in raw:
        u = it.get("sourceUrl") or ""
        if not u or u in seen:
            continue
        seen.add(u)
        uniq.append(it)
    uniq.sort(key=lambda x: x.get("isoDate") or "", reverse=True)
    out = uniq[:PCM_MAX]
    for it in out:
        fill_item_photo(it)
        if not it.get("keypoints"):
            it["keypoints"] = make_keypoints(it.get("summary") or "")
        time.sleep(0.06)
    return out


def _nml_card_link(block: str) -> tuple[str, str] | None:
    """Title link from a NewMobileLife listing card.

    Older cards used ``h2.cs-entry__title`` with a text-only anchor. Current
    cards use a plain ``h2`` whose anchor may wrap ``span.ph`` fragments or
    hold the headline as text.
    """
    m = re.search(r'<h2\b[^>]*>\s*<a\b([^>]*)>(.*?)</a>', block, re.S | re.I)
    if not m:
        return None
    href_m = re.search(r'\bhref="([^"]+)"', m.group(1), re.I)
    if not href_m:
        return None
    url = unescape(href_m.group(1).strip())
    title = to_hant(strip_tags(m.group(2)))
    if not url.startswith("http") or not title:
        return None
    return url, title


def _nml_card_img(block: str) -> str:
    for pat in (
        r'\bdata-lazy-src="(https://[^"]+)"',
        r'<noscript>\s*<img\b[^>]*\bsrc="(https://[^"]+)"',
        r'<img\b[^>]*\bsrc="(https://[^"]+)"',
    ):
        m = re.search(pat, block, re.I | re.S)
        if m:
            return m.group(1)
    return ""


def _nml_card_date(block: str, url: str, today: date) -> tuple[str, date]:
    dm = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)
    if dm:
        iso = f"{dm.group(1)}-{dm.group(2)}-{dm.group(3)}"
        try:
            return iso, date.fromisoformat(iso)
        except ValueError:
            pass
    tm = re.search(r'<time\b[^>]*\bdatetime="(\d{4}-\d{2}-\d{2})"', block, re.I)
    if tm:
        iso = tm.group(1)
        try:
            return iso, date.fromisoformat(iso)
        except ValueError:
            pass
    return today.isoformat(), today


def _nml_item(url: str, title: str, summary: str, img: str, iso: str, d: date) -> dict:
    aid = slug_from_url(url)
    return {
        "title": title,
        "summary": summary,
        "sourceName": "NewMobileLife 流動日報",
        "sourceUrl": url,
        "img": img,
        "imgKind": "og" if img else "",
        "imgCreator": "",
        "imgLicense": "",
        "imgSource": url if img else "",
        "date": zh_date(d),
        "isoDate": iso,
        "ci": 5,
        "kind": "external",
        "isNew": False,
        "_sec_label": "限時情報王",
        "articleId": aid,
        "articleUrl": f"articles/{aid}.html",
        "embedded": summary,
    }


def parse_nml_links(html: str, today: date) -> list[dict]:
    """Title links to dated posts, used when listing cards change wrapper markup."""
    items: list[dict] = []
    seen: set[str] = set()
    for m in re.finditer(
        r'<a\b[^>]*href="(https://www\.newmobilelife\.com/20\d{2}/\d{2}/\d{2}/[^"]+)"[^>]*>(.*?)</a>',
        html or "",
        re.S | re.I,
    ):
        url = unescape(m.group(1).strip())
        title = to_hant(re.sub(r"\s+", " ", strip_tags(m.group(2))).strip())
        if not title or len(title) < 8 or url in seen:
            continue
        seen.add(url)
        iso, d = _nml_card_date("", url, today)
        items.append(_nml_item(url, title, "", "", iso, d))
    return items


def parse_nml(html: str, today: date) -> list[dict]:
    items = []
    seen: set[str] = set()
    for block in re.findall(r"<article\b[^>]*>(.*?)</article>", html or "", re.S):
        link = _nml_card_link(block)
        if not link:
            href_m = NML_POST_HREF.search(block)
            if not href_m:
                continue
            url = unescape(href_m.group(1).strip())
            title = ""
            tm = re.search(r"<h[1-3]\b[^>]*>(.*?)</h[1-3]>", block, re.S | re.I)
            if tm:
                title = to_hant(re.sub(r"\s+", " ", strip_tags(tm.group(1))).strip())
            if not title:
                continue
        else:
            url, title = link
        img = upgrade_wp_img(_nml_card_img(block))
        ex = re.search(r'cs-entry__excerpt[^>]*>(.*?)</div>', block, re.S)
        summary = to_hant(strip_tags(ex.group(1))[:280] if ex else "")
        iso, d = _nml_card_date(block, url, today)
        if url in seen:
            continue
        seen.add(url)
        items.append(_nml_item(url, title, summary, img, iso, d))
    if len(items) < 5:
        for it in parse_nml_links(html, today):
            if it["sourceUrl"] in seen:
                continue
            seen.add(it["sourceUrl"])
            items.append(it)
    return items


def parse_nml_feed(xml: str, today: date) -> list[dict]:
    items: list[dict] = []
    for block in re.findall(r"<item\b[^>]*>(.*?)</item>", xml or "", re.S | re.I):
        title = clean_headline(to_hant(_rss_text(block, "title")))
        link = _rss_text(block, "link")
        if not title or "newmobilelife.com" not in (link or ""):
            continue
        desc = _rss_text(block, "description") or _rss_text(block, "content:encoded")
        summary = to_hant(re.sub(r"\s+", " ", strip_tags(unescape(desc or "")))[:280])
        if is_dump_summary(summary):
            summary = ""
        iso, d = _nml_card_date(block, link, today)
        pd = _rss_text(block, "pubDate") or _rss_text(block, "dc:date")
        if pd:
            try:
                raw_dt = parsedate_to_datetime(pd)
                if raw_dt.tzinfo is None:
                    raw_dt = raw_dt.replace(tzinfo=TZ)
                d = raw_dt.astimezone(TZ).date()
                iso = d.isoformat()
            except Exception:
                pass
        img = rss_image(block) or rss_image(desc)
        if img:
            img = upgrade_wp_img(img)
        items.append(_nml_item(link, title, summary, img, iso, d))
    return items


def nml_from_existing(data: dict) -> list[dict]:
    """Keep the last published 限時情報王 / APP 優惠 cards when a listing parse is empty."""
    items: list[dict] = []
    seen: set[str] = set()
    for sec in data.get("sections") or []:
        kind = sec.get("kind")
        label = sec.get("label") or ""
        if kind not in ("external", "app") and label not in ("限時情報王", APP_LABEL):
            continue
        for it in sec.get("items") or []:
            rec = dict(it)
            hantify_item(rec)
            url = rec.get("sourceUrl") or ""
            if url and url in seen:
                continue
            if url:
                seen.add(url)
            if news_within_keep(rec):
                items.append(rec)
    return items


def _rss_text(block: str, name: str) -> str:
    m = re.search(rf"<{name}(?:\s[^>]*)?>(.*?)</{name}>", block, re.S | re.I)
    if not m:
        return ""
    s = m.group(1).strip()
    cm = re.match(r"<!\[CDATA\[(.*)\]\]>$", s, re.S)
    return unescape(cm.group(1) if cm else s).strip()


def _norm_headline(title: str) -> str:
    title = re.sub(r"\s*[-–—|｜]\s*[^|-–—｜]{1,20}$", "", title)
    title = re.sub(r"[「」『』《》【】()（）\[\]\s\-—:：,，.。!！?？、·]+", "", title)
    return title.lower()


def _headline_grams(title: str) -> set[str]:
    s = _norm_headline(title)
    if len(s) < 2:
        return set(s)
    return {s[i : i + 2] for i in range(len(s) - 1)}


def story_key(title: str) -> str:
    t = title or ""
    t = re.sub(r"\s*[-–—|｜]\s*[^|-–—｜]{1,30}$", "", t)
    t = re.sub(r"playstation\s*6", "ps6", t, flags=re.I)
    t = re.sub(r"playstation", "ps", t, flags=re.I)
    t = t.replace("恒指", "港股").replace("低開", "開跌").replace("記憶體", "ram")
    t = t.lower()
    t = re.sub(r"[「」『』《》【】()（）\[\]\s\-—:：,，.。!！?？、·0-9０-９%％$＄￥¥]+", "", t)
    return t


def _lcs_span(a: str, b: str) -> str:
    best = ""
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
                if k > len(best):
                    best = a[i : i + k]
    return best


def _cov(short: str, long: str) -> float:
    if len(short) < 2 or len(long) < 2:
        return 0.0
    gs = {short[i : i + 2] for i in range(len(short) - 1)}
    gl = {long[i : i + 2] for i in range(len(long) - 1)}
    return len(gs & gl) / len(gs) if gs else 0.0


def same_story(a: str, b: str) -> bool:
    """True when two headlines are the same event, not merely the same product."""
    ra = re.match(r"【([^】]{1,8})】", a or "")
    rb = re.match(r"【([^】]{1,8})】", b or "")
    if ra and rb and ra.group(1) != rb.group(1):
        return False
    sa, sb = story_key(a), story_key(b)
    if len(sa) < 8 or len(sb) < 8:
        return False
    short, long = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    if sa == sb or (len(short) >= 12 and short in long):
        return True
    full = _cov(short, long)
    frag = _lcs_span(sa, sb)
    sa2 = sa.replace(frag, "", 1) if frag else sa
    sb2 = sb.replace(frag, "", 1) if frag else sb
    s2, l2 = (sa2, sb2) if len(sa2) <= len(sb2) else (sb2, sa2)
    after = _cov(s2, l2)
    latin = bool(frag) and bool(re.fullmatch(r"[a-z0-9]+", frag))
    if full >= 0.70 and len(short) >= 10:
        return True
    if after >= 0.35 and len(frag) >= 6 and len(s2) >= 6 and not latin:
        return True
    if after >= 0.55 and len(frag) >= 6 and len(s2) >= 6:
        return True
    nums_a = {n for n in re.findall(r"\d{3,}", a or "") if not n.startswith("202")}
    nums_b = {n for n in re.findall(r"\d{3,}", b or "") if not n.startswith("202")}
    if nums_a & nums_b and full >= 0.40 and len(frag) >= 5:
        return True
    return False


def headlines_similar(a: str, b: str) -> bool:
    ga, gb = _headline_grams(a), _headline_grams(b)
    if not ga or not gb:
        return False
    inter = len(ga & gb)
    if inter >= 4 and inter / len(ga | gb) >= 0.38:
        return True
    sa, sb = _norm_headline(a), _norm_headline(b)
    if len(sa) >= 8 and len(sb) >= 8 and (sa[:8] in sb or sb[:8] in sa):
        return True
    return False


def headlines_related(a: str, b: str) -> bool:
    if headlines_similar(a, b):
        return True
    sa, sb = _norm_headline(a), _norm_headline(b)
    if len(sa) < 6 or len(sb) < 6:
        return False
    grams_a = {sa[i : i + 4] for i in range(len(sa) - 3)}
    grams_b = {sb[i : i + 4] for i in range(len(sb) - 3)}
    return len(grams_a & grams_b) >= 3


def parse_rss_feed(xml: str, default_source: str) -> list[dict]:
    out = []
    for block in re.findall(r"<item\b[^>]*>(.*?)</item>", xml, re.S | re.I):
        title = to_hant(_rss_text(block, "title"))
        if not title or WIRE_SKIP_TITLE.search(title) or not is_mostly_chinese(title):
            continue
        src_m = re.search(r"<source[^>]*>(.*?)</source>", block, re.S | re.I)
        source = unescape(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", src_m.group(1)).strip()) if src_m else default_source
        source = zh_source(source or default_source)
        title_clean = clean_headline(re.sub(r"\s*[-–—]\s*" + re.escape(source) + r"\s*$", "", title).strip() or title)
        if not is_mostly_chinese(title_clean):
            continue
        link = _rss_text(block, "link")
        desc = _rss_text(block, "description")
        pd = _rss_text(block, "pubDate") or _rss_text(block, "dc:date")
        dt = None
        if pd:
            try:
                raw_dt = parsedate_to_datetime(pd)
                if raw_dt.tzinfo is None:
                    raw_dt = raw_dt.replace(tzinfo=TZ)
                dt = raw_dt.astimezone(TZ)
            except Exception:
                try:
                    dt = datetime.fromisoformat(pd.replace("Z", "+00:00")).astimezone(TZ)
                except Exception:
                    dt = None
        desc_html = unescape(desc)
        related = []
        for href, ht, font in re.findall(
            r'<a href="([^"]+)"[^>]*>([^<]+)</a>\s*(?:&nbsp;|\xa0|\s)*<font[^>]*>([^<]+)</font>',
            desc_html,
        ):
            if "查看更多" in ht:
                continue
            rel_title = clean_headline(to_hant(unescape(ht).strip()))
            if not is_mostly_chinese(rel_title):
                continue
            related.append(
                {
                    "title": rel_title,
                    "url": href,
                    "source": zh_source(unescape(font).strip()),
                }
            )
        if not related:
            related = [{"title": title_clean, "url": link, "source": source}]
        sources = list(dict.fromkeys([source] + [r["source"] for r in related if r.get("source")]))
        summary = to_hant(re.sub(r"\s+", " ", strip_tags(desc_html))[:280])
        if is_dump_summary(summary):
            summary = ""
        img = rss_image(block) or rss_image(desc_html)
        out.append(
            {
                "title": title_clean,
                "source": source,
                "url": link,
                "summary": summary,
                "dt": dt,
                "related": related,
                "sources": sources,
                "img": img,
            }
        )
    return out


def wire_body_html(item: dict) -> str:
    names = item.get("sourceName") or WIRE_LABEL
    parts = [source_notice(names)]
    img = item.get("img") or ""
    if img:
        parts.append(f'<p><img src="{escape(img, True)}" alt=""></p>')
    paras = item.get("_paras") or []
    if paras:
        parts.append("<h3>正文</h3>")
        for p in paras[:24]:
            parts.append(f"<p>{escape(p)}</p>")
    else:
        summary = item.get("summary") or ""
        if summary:
            parts.append(f"<h3>正文</h3><p>{escape(summary)}</p>")
    related = item.get("related") or []
    if related:
        parts.append("<h3>各方報道</h3><ul>")
        seen = set()
        for r in related:
            url = r.get("url") or ""
            src = r.get("source") or ""
            key = url or (src + r.get("title", ""))
            if not src or key in seen:
                continue
            seen.add(key)
            href = escape(url, True) if url.startswith("http") else ""
            label = escape(src)
            tit = escape(r.get("title") or "")
            if href:
                parts.append(f'<li><a href="{href}" target="_blank" rel="noopener noreferrer">{label}</a>：{tit}</li>')
            else:
                parts.append(f"<li>{label}：{tit}</li>")
        parts.append("</ul>")
    return "".join(parts)


def build_clustered_news(
    today: date,
    feeds: list[tuple[str, str]],
    *,
    label: str,
    kind: str,
    aid_prefix: str,
    max_items: int,
    hours: int,
    log_name: str,
    title_ok=None,
) -> tuple[list[dict], dict[str, str]]:
    """Fetch RSS feeds, merge same-event headlines, build cards + reader bodies."""
    raw: list[dict] = []
    for name, url in feeds:
        try:
            xml = fetch(url, timeout=20)
            items = parse_rss_feed(xml, name)
            if title_ok:
                items = [it for it in items if title_ok(it.get("title") or "")]
            print(log_name, name, len(items))
            raw.extend(items)
        except Exception as e:
            print(f"{log_name} fetch fail", name, e)
    clusters: list[dict] = []
    for it in raw:
        placed = False
        for c in clusters:
            if headlines_similar(it["title"], c["title"]) or same_story(it["title"], c["title"]):
                c["members"].append(it)
                for s in it["sources"]:
                    if s and s not in c["sources"]:
                        c["sources"].append(s)
                have = {x.get("url") for x in c["related"]}
                for r in it["related"]:
                    if r.get("url") not in have:
                        c["related"].append(r)
                        have.add(r.get("url"))
                if (
                    it.get("summary")
                    and not is_dump_summary(it["summary"])
                    and summary_score(it["summary"]) > summary_score(c.get("summary") or "")
                ):
                    c["summary"] = it["summary"]
                if it.get("img") and not c.get("img"):
                    c["img"] = it["img"]
                placed = True
                break
        if not placed:
            clusters.append(
                {
                    "title": it["title"],
                    "members": [it],
                    "sources": list(it["sources"]),
                    "related": list(it["related"]),
                    "summary": it.get("summary") or "",
                    "dt": it.get("dt"),
                    "img": it.get("img") or "",
                }
            )
    cut = datetime.now(TZ) - timedelta(hours=hours)
    fresh = []
    for c in clusters:
        dts = [m["dt"] for m in c["members"] if m.get("dt")]
        c["dt"] = max(dts) if dts else None
        if c["dt"] and c["dt"] < cut:
            continue
        if WIRE_SKIP_TITLE.search(c["title"] or "") or not is_mostly_chinese(c["title"] or ""):
            continue
        fresh.append(c)
    fresh.sort(key=lambda c: (-len(c["sources"]), -(c["dt"].timestamp() if c["dt"] else 0)))
    with_art = [
        c
        for c in fresh
        if any(is_article_url(m.get("url") or "") for m in c["members"])
        or any(is_article_url(r.get("url") or "") for r in c["related"])
    ]
    chosen: list[dict] = []
    seen_c: set[int] = set()

    def _take(pool: list[dict], limit: int) -> None:
        for c in pool:
            k = id(c)
            if k in seen_c:
                continue
            seen_c.add(k)
            chosen.append(c)
            if len(chosen) >= limit:
                return

    _take(fresh, 16)
    _take(with_art, max_items)
    _take(fresh, max_items)
    chosen = chosen[:max_items]
    g_urls: list[str] = []
    for c in chosen:
        rows = list(c.get("related") or []) + list(c.get("members") or [])
        rows.sort(
            key=lambda r: (
                2
                if "rthk" in (r.get("source") or "").lower()
                or "香港電台" in (r.get("source") or "")
                else 0
            )
        )
        n = 0
        for r in rows:
            u = (r.get("url") if isinstance(r, dict) else "") or ""
            if is_google_news(u):
                g_urls.append(u)
                n += 1
                if n >= 6:
                    break
    print(f"{log_name} gnews unwrap", len(g_urls))
    unwrap_google_urls(g_urls)
    for c in chosen:
        for bucket in (c.get("related") or [], c.get("members") or []):
            for r in bucket:
                if not isinstance(r, dict):
                    continue
                dest = _GNEWS_CACHE.get(r.get("url") or "")
                if dest:
                    r["url"] = dest
    donors = [it for it in raw if it.get("img") or is_article_url(it.get("url") or "")]
    copy_donors = [it for it in raw if is_article_url(it.get("url") or "")]
    for c in chosen:
        if looks_like_photo(c.get("img") or ""):
            continue
        for it in donors:
            if not headlines_similar(c["title"], it["title"]):
                continue
            if looks_like_photo(it.get("img") or ""):
                c["img"] = it["img"]
                break
            img = fetch_og_image(it.get("url") or "")
            time.sleep(0.08)
            if img:
                c["img"] = img
                if it.get("url") and it["url"] not in {r.get("url") for r in c["related"]}:
                    c["related"].append(
                        {
                            "title": it.get("title") or c["title"],
                            "url": it["url"],
                            "source": it.get("source") or "",
                        }
                    )
                break
    items = []
    bodies: dict[str, str] = {}
    used_ids: set[str] = set()
    for c in chosen:
        sources = [zh_source(s) for s in c["sources"] if s][:8]
        sources = list(dict.fromkeys(sources))
        related = c["related"][:10]
        for r in related:
            r["title"] = clean_headline(to_hant(r.get("title") or ""))
            r["source"] = zh_source(r.get("source") or "")
        primary = next((r for r in related if (r.get("url") or "").startswith("http")), {})
        url = primary.get("url") or (c["members"][0].get("url") if c["members"] else "")
        if not url:
            continue
        dt = c["dt"] or datetime.now(TZ)
        d = dt.date()
        digest = hashlib.sha1((c["title"] or url).encode("utf-8")).hexdigest()[:12]
        aid = f"{aid_prefix}-{digest}"
        if aid in used_ids:
            aid = (
                f"{aid_prefix}-"
                + hashlib.sha1((c["title"] + dt.strftime("%H%M")).encode("utf-8")).hexdigest()[:12]
            )
        used_ids.add(aid)
        src_label = " · ".join(sources[:4]) if sources else label
        if len(sources) > 4:
            src_label += f" 等{len(sources)}家"
        summary = (c.get("summary") or "").strip()
        if is_dump_summary(summary):
            summary = ""
        if not summary:
            summary = "、".join(sources[:6]) + " 均有報道。"
        kps = []
        for r in related:
            s = (r.get("source") or "").strip()
            if s and s not in kps:
                kps.append(s)
        extra = [r.get("url") or "" for r in related]
        extra.extend(m.get("url") or "" for m in c.get("members") or [])
        extra.extend(
            it.get("url") or ""
            for it in copy_donors
            if headlines_related(c["title"], it["title"])
        )
        item = {
            "title": clean_headline(to_hant(c["title"])),
            "summary": to_hant(summary[:280]),
            "sourceName": src_label,
            "sourceUrl": url,
            "img": c.get("img") or "",
            "imgKind": "og" if c.get("img") else "",
            "imgCreator": "",
            "imgLicense": "",
            "imgSource": url if c.get("img") else "",
            "date": zh_date(d),
            "isoDate": d.isoformat(),
            "ci": CI[label],
            "kind": kind,
            "isNew": d == today,
            "_sec_label": label,
            "articleId": aid,
            "articleUrl": f"articles/{aid}.html",
            "embedded": summary[:280],
            "keypoints": kps[:8],
            "related": related,
        }
        fill_item_photo(item, extra)
        fill_item_copy(item, extra)
        bodies[aid] = wire_body_html(item)
        item.pop("related", None)
        item.pop("_paras", None)
        items.append(item)
    return items, bodies


def news_feeds() -> list[tuple[str, str]]:
    """今日要聞 = 國際／兩岸要聞 + 香港本地媒體，同一 URL 只抓一次。"""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for name, url in list(WIRE_FEEDS) + list(LOCAL_FEEDS):
        if url in seen:
            continue
        seen.add(url)
        out.append((name, url))
    return out


def is_ai_industry_title(title: str) -> bool:
    return bool(AI_INDUSTRY_RX.search(title or ""))


_AI_ENTITY = re.compile(
    r"DeepSeek|OpenAI|Anthropic|Gemini|Claude|英偉達|英伟达|NVIDIA|ChatGPT|MiniMax",
    re.I,
)
_AI_BAN = re.compile(r"禁|移除")


def ai_industry_dup(a: str, b: str) -> bool:
    if same_story(a, b) or headlines_similar(a, b):
        return True
    ea = {m.group(0).lower() for m in _AI_ENTITY.finditer(a or "")}
    eb = {m.group(0).lower() for m in _AI_ENTITY.finditer(b or "")}
    if ea & eb and _AI_BAN.search(a or "") and _AI_BAN.search(b or ""):
        return True
    return False


def supplement_ai_industry(aihot: dict[str, list[dict]], today: date) -> dict[str, str]:
    """Fill 行業動態 from other AI sites when AI HOT itself is thin."""
    items, bodies = build_clustered_news(
        today,
        AI_INDUSTRY_FEEDS,
        label="行业动态",
        kind="aihot",
        aid_prefix="aiind",
        max_items=AI_INDUSTRY_MAX,
        hours=AI_INDUSTRY_HOURS,
        log_name="aiind",
        title_ok=is_ai_industry_title,
    )
    have = [it.get("title") or "" for rows in aihot.values() for it in rows]
    added: list[dict] = []
    for it in items:
        title = it.get("title") or ""
        if any(ai_industry_dup(title, prev) for prev in have if prev):
            continue
        it["kind"] = "aihot"
        it["ci"] = CI["行业动态"]
        it["_sec_label"] = AIHOT_SHOW["行业动态"]
        added.append(it)
        have.append(title)
    folded: list[dict] = []
    for it in added:
        hit = next((c for c in folded if ai_industry_dup(c.get("title") or "", it.get("title") or "")), None)
        if not hit:
            folded.append(it)
            continue
        names = []
        for part in ((hit.get("sourceName") or "") + " · " + (it.get("sourceName") or "")).split("·"):
            part = re.sub(r"等\d+家", "", part).strip()
            if part and part not in names:
                names.append(part)
        hit["sourceName"] = " · ".join(names[:4]) + (f" 等{len(names)}家" if len(names) > 4 else "")
        extra = bodies.get(it.get("articleId") or "")
        if extra and hit.get("articleId") in bodies:
            bodies[hit["articleId"]] += "<h3>同一事件的其他報道</h3>" + extra
        if (it.get("summary") or "") and len(it.get("summary") or "") > len(hit.get("summary") or ""):
            hit["summary"] = it["summary"]
    aihot["行业动态"] = list(aihot.get("行业动态") or []) + folded
    print("ai industry extra", len(folded), "total", len(aihot["行业动态"]))
    return {it["articleId"]: bodies[it["articleId"]] for it in folded if it.get("articleId") in bodies}


def build_wire_items(today: date) -> tuple[list[dict], dict[str, str]]:
    return build_clustered_news(
        today,
        news_feeds(),
        label=WIRE_LABEL,
        kind="wire",
        aid_prefix="wire",
        max_items=WIRE_MAX,
        hours=WIRE_HOURS,
        log_name="wire",
    )


def notice_html(url: str) -> str:
    safe = url.replace('"', "&quot;")
    return (
        f'<div class="notice">原文頁面無法擷取全文，請<a href="{safe}" '
        'target="_blank" rel="noopener noreferrer">點此查看原文 ↗</a>。</div>'
    )


def write_article(item: dict, body_html: str) -> None:
    p = ROOT / "articles" / f"{item['articleId']}.html"
    title = item["title"].replace("<", "")
    body = body_html or f"<p>{escape(item.get('summary') or item.get('embedded') or '')}</p>"
    # Do not use str.format: article CSS and body text both contain `{...}`.
    p.write_text(
        ARTICLE_TPL.replace("__TITLE__", title)
        .replace("__BODY__", body)
        .replace("__URL__", item["sourceUrl"]),
        encoding="utf-8",
    )


def main() -> None:
    global NEWS_KEEP_FROM
    today = datetime.now(TZ).date()
    NEWS_KEEP_FROM = news_keep_from(today)
    iso = today.isoformat()
    print("news keep from", NEWS_KEEP_FROM.isoformat(), "run", iso)
    html_path = ROOT / "index.html"
    html = html_path.read_text(encoding="utf-8")
    m = re.search(r"const DATA = (\{.*?\});\n", html)
    if not m:
        raise SystemExit("const DATA not found in index.html")
    nml_m = re.search(r"const NML = \{total:(\d+), shown:(\d+), newCount:(\d+)\};", html)
    data = json.loads(m.group(1))
    old_total = int(nml_m.group(1)) if nml_m else 0
    article_dates = load_article_dates()
    remember_data_dates(data, article_dates)

    prev_nml_urls = {
        it["sourceUrl"]
        for sec in data["sections"]
        if sec.get("kind") == "external"
        for it in sec.get("items", [])
    }

    try:
        aihot = load_aihot(today)
    except Exception as e:
        print("aihot fetch fail", e)
        aihot = {k: [] for k in AIHOT_LABELS}
    aihot_n = sum(len(v) for v in aihot.values())
    if aihot_n == 0:
        print(f"AI HOT {iso} parsed 0 articles, keeping previous AI HOT cards")
        aihot = aihot_from_existing(data)
        aihot_n = sum(len(v) for v in aihot.values())
    else:
        for items in aihot.values():
            for it in items:
                fill_item_photo(it)
                fill_item_copy(it, [aihot_item_url(it), it.get("sourceUrl") or ""])
    for lab in list(aihot):
        aihot[lab] = [it for it in aihot[lab] if news_within_keep(it)]
    aihot_n = sum(len(v) for v in aihot.values())

    industry_bodies: dict[str, str] = {}
    try:
        industry_bodies = supplement_ai_industry(aihot, today)
        aihot_n = sum(len(v) for v in aihot.values())
    except Exception as e:
        print("ai industry fail", e)
    for lab in list(aihot):
        aihot[lab] = [it for it in aihot[lab] if news_within_keep(it)]
    aihot_n = sum(len(v) for v in aihot.values())

    nml_items: list[dict] = []
    for url in NML_LISTS:
        try:
            got = parse_nml(fetch(url), today)
            print("nml list", url.split("newmobilelife.com")[-1], len(got))
            nml_items.extend(got)
        except Exception as e:
            print("nml fetch fail", url, e)
    listing_n = len({it["sourceUrl"] for it in nml_items})
    for url in NML_FEEDS:
        try:
            got = parse_nml_feed(fetch(url), today)
            print("nml feed", url.split("newmobilelife.com")[-1], len(got))
            nml_items.extend(got)
        except Exception as e:
            print("nml feed fail", url, e)
    if listing_n == 0:
        print("NML listing parsed 0 articles, using RSS feeds")

    uniq, seen = [], set()
    for it in nml_items:
        if it["sourceUrl"] in seen:
            continue
        seen.add(it["sourceUrl"])
        uniq.append(it)
    uniq = [it for it in uniq if news_within_keep(it)]
    uniq.sort(key=lambda x: x["isoDate"], reverse=True)
    app_items = [it for it in uniq if is_app_promo(it)][:APP_MAX]
    nml40 = [it for it in uniq if not is_app_promo(it)][:NML_MAX]
    if not nml40 and not app_items:
        print("NML parsed 0 articles, keeping previous 限時情報王 / APP 優惠 cards")
        uniq = nml_from_existing(data)
        uniq.sort(key=lambda x: x.get("isoDate") or "", reverse=True)
        app_items = [it for it in uniq if is_app_promo(it)][:APP_MAX]
        nml40 = [it for it in uniq if not is_app_promo(it)][:NML_MAX]
    for it in app_items:
        it["ci"] = CI[APP_LABEL]
        it["kind"] = "app"
        it["_sec_label"] = APP_LABEL
    for it in nml40 + app_items:
        it["isNew"] = it.get("isoDate") == iso
        fill_item_photo(it)
        if not (it.get("summary") or "").strip():
            fill_item_copy(it)
            if it.get("summary"):
                it["embedded"] = it["summary"]
        if not it.get("keypoints"):
            it["keypoints"] = make_keypoints(it.get("summary") or "")
    new_count = sum(1 for it in nml40 if it["isNew"])
    added = sum(1 for it in nml40 + app_items if it["sourceUrl"] not in prev_nml_urls)

    wire_items: list[dict] = []
    wire_bodies: dict[str, str] = {}
    try:
        wire_items, wire_bodies = build_wire_items(today)
    except Exception as e:
        print("wire fail", e)
    wire_items = [it for it in wire_items if news_within_keep(it)]

    pcm_items: list[dict] = []
    try:
        pcm_items = build_pcm_items(today)
    except Exception as e:
        print("pcm fail", e)
    pcm_items = [it for it in pcm_items if news_within_keep(it)]
    pcm_fresh = [it for it in pcm_items if pcm_item_in_latest_window(it, today)]
    if not pcm_fresh:
        print("PCM parse has no yesterday/today items, keeping previous PCM cards")
        pcm_items = pcm_from_existing(data, today)

    deals = next(s for s in data["sections"] if s.get("kind") == "deals")
    deals["label"] = to_hant(deals.get("label") or "熱門優惠")
    for it in deals.get("items") or []:
        hantify_item(it)

    keep = {it["sourceUrl"] for it in nml40}
    keep.update(it["sourceUrl"] for it in app_items)
    keep.update(it["sourceUrl"] for it in pcm_items)
    for items in aihot.values():
        keep.update(it["sourceUrl"] for it in items)
    keep.update(it["sourceUrl"] for it in deals["items"])
    keep.update(it["sourceUrl"] for it in wire_items)

    dropped_ids: set[str] = set()
    old = []
    for it in data.get("old") or []:
        rec = hantify_item(it)
        remember_item_date(rec, article_dates)
        if news_within_keep(rec):
            url = rec.get("sourceUrl") or ""
            # Restored PCM cards belong on 最新, not duplicated in 舊聞.
            if url and url in keep and is_pcm_item(rec):
                continue
            old.append(rec)
        elif rec.get("articleId"):
            dropped_ids.add(rec["articleId"])
    old_urls = {it.get("sourceUrl") for it in old}
    for sec in data["sections"]:
        if sec.get("kind") in ("deals", "wire", "local"):
            continue
        for it in sec.get("items") or []:
            u = it.get("sourceUrl")
            if not u or u in keep or u in old_urls:
                continue
            rec = {k: it.get(k) for k in (
                "title", "summary", "sourceName", "sourceUrl", "img", "imgKind",
                "imgCreator", "imgLicense", "imgSource", "date", "isoDate",
                "articleId", "articleUrl", "ci", "kind",
            )}
            rec["board"] = show_label(sec.get("label") or it.get("_sec_label") or "其他")
            rec["keypoints"] = it.get("keypoints") or []
            hantify_item(rec)
            remember_item_date(rec, article_dates)
            if not news_within_keep(rec):
                if rec.get("articleId"):
                    dropped_ids.add(rec["articleId"])
                continue
            old.insert(0, rec)
            old_urls.add(u)
    for it in old:
        if is_app_promo(it):
            it["board"] = APP_LABEL
            it["ci"] = CI[APP_LABEL]
            it["kind"] = "app"
        elif it.get("kind") == "pcm" or "pcmarket.com.hk" in (it.get("sourceUrl") or ""):
            it["board"] = PCM_LABEL
            it["ci"] = CI[PCM_LABEL]
            it["kind"] = "pcm"

    sections = []
    if nml40:
        sections.append({"label": "限時情報王", "items": nml40, "kind": "external", "ci": 5})
    if wire_items:
        sections.append({"label": WIRE_LABEL, "items": wire_items, "kind": "wire", "ci": CI[WIRE_LABEL]})
    for lab in AIHOT_LABELS:
        if aihot[lab]:
            sections.append(
                {
                    "label": AIHOT_SHOW.get(lab, to_hant(lab)),
                    "items": aihot[lab],
                    "kind": "aihot",
                    "ci": CI[lab],
                }
            )
    sections.append(deals)
    if pcm_items:
        sections.append({"label": PCM_LABEL, "items": pcm_items, "kind": "pcm", "ci": CI[PCM_LABEL]})
    if app_items:
        sections.append({"label": APP_LABEL, "items": app_items, "kind": "app", "ci": CI[APP_LABEL]})

    def _item_day(it: dict) -> date | None:
        raw = (it.get("isoDate") or "")[:10]
        try:
            return date.fromisoformat(raw)
        except Exception:
            return None

    kept_sections = []
    moved = 0
    for sec in sections:
        if sec.get("kind") == "deals":
            kept_sections.append(sec)
            continue
        fresh, aged = [], []
        for it in sec.get("items") or []:
            day = _item_day(it)
            if day is not None and day < latest_board_start(today):
                aged.append(it)
            else:
                fresh.append(it)
        for it in aged:
            u = it.get("sourceUrl")
            remember_item_date(it, article_dates)
            if not news_within_keep(it):
                if it.get("articleId"):
                    dropped_ids.add(it["articleId"])
                continue
            if u and u in old_urls:
                continue
            rec = {k: it.get(k) for k in (
                "title", "summary", "sourceName", "sourceUrl", "img", "imgKind",
                "imgCreator", "imgLicense", "imgSource", "date", "isoDate",
                "articleId", "articleUrl", "ci", "kind",
            )}
            rec["board"] = sec.get("label") or "其他"
            rec["keypoints"] = it.get("keypoints") or []
            hantify_item(rec)
            old.insert(0, rec)
            if u:
                old_urls.add(u)
            moved += 1
        if fresh:
            sec = dict(sec)
            sec["items"] = fresh
            kept_sections.append(sec)
    sections = kept_sections
    print("moved to old", moved, "before", iso)

    flat = []
    for sec in sections:
        for it in sec["items"]:
            row = dict(it)
            row["_sec_label"] = sec["label"]
            flat.append(row)

    yday = latest_board_start(today)
    data["reportHuman"] = f"{today.year}年{today.month}月{today.day}日 周{WEEK[today.weekday()]}"
    data["windowHuman"] = (
        f"{yday.month}月{yday.day}日 周{WEEK[yday.weekday()]} — "
        f"{today.month}月{today.day}日 周{WEEK[today.weekday()]}（香港時間，含昨天與今天）"
    )
    data["generatedHuman"] = zh_long(today, "08:00")
    data["updatedHuman"] = zh_long(today, datetime.now(TZ).strftime("%H:%M"))
    data["cardDate"] = zh_date(today)
    # ISO bounds for the in-page archive pass. Stale cached HTML must age
    # against this digest window, not a later wall-clock "yesterday".
    data["reportDate"] = iso
    data["keepFrom"] = yday.isoformat()
    data["source"] = "AIHOT"
    data["canonical"] = f"{AIHOT_BASE}/daily/{iso}"
    data["sections"] = sections
    data["flat"] = flat
    data["old"] = old

    nml_today = next((len(s["items"]) for s in sections if s.get("kind") == "external"), 0)
    nml_js = "const NML = {total:%d, shown:%d, newCount:%d};" % (
        old_total + added, nml_today, new_count
    )
    html2 = html[: m.start()] + "const DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n" + html[m.end() :]
    html2 = re.sub(r"const NML = [^;]+;", nml_js, html2, count=1)
    html2 = re.sub(r"<title>[^<]*</title>", f"<title>AI HOT 日報 · {iso}</title>", html2, count=1)
    html_path.write_text(html2, encoding="utf-8")

    aj_path = ROOT / "articles.js"
    aj = aj_path.read_text(encoding="utf-8")
    am = re.search(r"window\.ARTICLES = (\{.*\});\s*$", aj, re.S)
    articles = json.loads(am.group(1)) if am else {}
    articles = {aid: to_hant(body) if isinstance(body, str) else body for aid, body in articles.items()}
    ok = fail = skip = kept = 0
    seen_aids: set[str] = set()
    fill_items = []
    for it in list(flat) + list(old):
        if it.get("kind") == "deals":
            continue
        aid = it.get("articleId")
        if not aid or aid in seen_aids:
            continue
        seen_aids.add(aid)
        fill_items.append(it)
    front_ids = {id(it) for it in flat}
    archive_before = latest_board_start(today).isoformat()
    for it in fill_items:
        aid = it["articleId"]
        day = (it.get("isoDate") or "")[:10]
        # Historical stubs used to be re-fetched on every run (hundreds of
        # AI HOT item pages). Only the latest board, and anything just archived
        # from yesterday, still need a body.
        if id(it) not in front_ids and (not day or day < archive_before):
            articles.setdefault(aid, notice_html(it.get("sourceUrl") or ""))
            continue
        if it.get("kind") in ("wire", "local"):
            body = wire_bodies.get(aid)
            if body:
                articles[aid] = body
                if it in flat:
                    write_article(it, body)
            elif aid not in articles:
                articles[aid] = notice_html(it["sourceUrl"])
            continue
        if aid in industry_bodies:
            articles[aid] = industry_bodies[aid]
            if it in flat:
                write_article(it, industry_bodies[aid])
            ok += 1
            continue
        cur = articles.get(aid, "")
        filled_now = False
        if not is_stub(cur):
            cover = it.get("img") or ""
            if cover and "<img" not in cur:
                cur = f'<p><img src="{escape(cover, True)}" alt=""></p>' + cur
                articles[aid] = cur
            skip += 1
        elif it.get("kind") == "aihot":
            live = bool(it.get("itemUrl")) or (aid or "").startswith("cmt")
            if not live:
                if not cur:
                    articles.setdefault(aid, notice_html(it.get("sourceUrl") or ""))
                    kept += 1
            else:
                body = fetch_aihot_item_body(it)
                time.sleep(0.12)
                if body:
                    articles[aid] = body
                    ok += 1
                    filled_now = True
                else:
                    articles.setdefault(aid, notice_html(it.get("sourceUrl") or aihot_item_url(it)))
                    fail += 1
        elif can_extract(it["sourceUrl"]):
            body = fetch_article_body(it["sourceUrl"], it.get("sourceName") or "")
            time.sleep(0.12)
            if body:
                articles[aid] = body
                ok += 1
                filled_now = True
            else:
                articles.setdefault(aid, notice_html(it["sourceUrl"]))
                fail += 1
        else:
            articles.setdefault(aid, notice_html(it["sourceUrl"]))
            kept += 1
        if it in flat or filled_now:
            write_article(it, articles.get(aid, ""))
    kept_ids = {
        it.get("articleId")
        for it in list(flat) + list(old)
        if it.get("articleId")
    }
    for it in list(flat) + list(old):
        remember_item_date(it, article_dates)
    drop_stored_articles(dropped_ids, kept_ids, articles, article_dates)
    leftover_dropped = drop_unlinked_old_articles(
        articles, kept_ids, article_dates, NEWS_KEEP_FROM
    )
    kept_dates = {
        aid: day
        for aid, day in article_dates.items()
        if aid in kept_ids or aid in articles
    }
    save_article_dates(kept_dates)
    aj_path.write_text(
        "window.ARTICLES = " + json.dumps(articles, ensure_ascii=False, separators=(",", ":")) + ";\n",
        encoding="utf-8",
    )

    print(nml_js)
    print("AIHOT", iso, aihot_n, {k: len(v) for k, v in aihot.items() if v})
    print("photos nml", sum(1 for it in nml40 if it.get("img")),
          "wire", sum(1 for it in wire_items if it.get("img")),
          "aihot", sum(1 for v in aihot.values() for it in v if it.get("img")),
          "pcm", sum(1 for it in pcm_items if it.get("img")))
    print("keypoints wire", sum(1 for it in wire_items if (it.get("keypoints") or [""])[0:1] and len((it.get("keypoints") or [""])[0]) > 18),
          "/", len(wire_items))
    print("flat", len(flat), "old", len(old), "added", added, "wire", len(wire_items),
          "pcm", len(pcm_items))
    print("bodies filled", ok, "fail", fail, "already", skip, "notice", kept)
    print("leftover bodies dropped", leftover_dropped)


def self_test() -> None:
    """Cutoff math and a fixture rebuild prune. No network."""
    global NEWS_KEEP_FROM, ROOT
    assert news_keep_from(date(2026, 12, 21)) == date(2026, 11, 21)
    assert news_keep_from(date(2026, 12, 22)) == date(2026, 11, 22)
    assert news_keep_from(date(2026, 3, 31)) == date(2026, 2, 28)
    assert news_keep_from(date(2024, 3, 31)) == date(2024, 2, 29)
    assert news_keep_from(date(2026, 1, 31)) == date(2025, 12, 31)
    assert news_keep_from(date(2026, 5, 31)) == date(2026, 4, 30)

    NEWS_KEEP_FROM = news_keep_from(date(2026, 12, 21))
    assert news_within_keep({"isoDate": "2026-11-21"})
    assert not news_within_keep({"isoDate": "2026-11-20"})
    assert news_within_keep({"title": "熱門優惠"})
    assert news_within_keep({"isoDate": ""})
    NEWS_KEEP_FROM = news_keep_from(date(2026, 3, 31))
    assert news_within_keep({"isoDate": "2026-02-28"})
    assert not news_within_keep({"isoDate": "2026-02-27"})
    assert news_within_keep({})

    import tempfile

    original_root = ROOT
    try:
        with tempfile.TemporaryDirectory() as tmp:
            ROOT = Path(tmp)
            articles_dir = ROOT / "articles"
            articles_dir.mkdir()
            keep_from = news_keep_from(date(2026, 12, 21))
            NEWS_KEEP_FROM = keep_from
            board = [
                {"articleId": "keep-today", "isoDate": "2026-12-21", "title": "today"},
                {"articleId": "keep-month", "isoDate": "2026-11-21", "title": "cutoff day"},
                {"articleId": "drop-old", "isoDate": "2026-11-20", "title": "too old"},
                {"articleId": "deal", "title": "熱門優惠"},
            ]
            archive = [
                {"articleId": "arch-keep", "isoDate": "2026-11-21", "title": "archive keep"},
                {"articleId": "arch-drop", "isoDate": "2026-11-20", "title": "archive drop"},
            ]
            kept_board = [it for it in board if news_within_keep(it)]
            kept_archive = [it for it in archive if news_within_keep(it)]
            assert [it["articleId"] for it in kept_board] == [
                "keep-today",
                "keep-month",
                "deal",
            ]
            assert [it["articleId"] for it in kept_archive] == ["arch-keep"]

            articles = {
                "keep-today": "today body",
                "keep-month": "cutoff body",
                "drop-old": "old board body",
                "arch-keep": "archive keep body",
                "arch-drop": "archive drop body",
                "linked-old-date": "still linked",
                "leftover-old": "leftover old body",
                "leftover-keep": "leftover last-month body",
                "leftover-undated": "leftover undated body",
            }
            for aid, body in articles.items():
                (articles_dir / f"{aid}.html").write_text(body, encoding="utf-8")
            (articles_dir / "leftover-old.html").write_text(
                '<p><a href="https://www.newmobilelife.com/2026/11/20/old-story/">查看原文 ↗</a></p>',
                encoding="utf-8",
            )
            (articles_dir / "leftover-keep.html").write_text(
                '<p><a href="https://www.newmobilelife.com/2026/11/21/keep-story/">查看原文 ↗</a></p>',
                encoding="utf-8",
            )
            dates = {
                "keep-today": "2026-12-21",
                "keep-month": "2026-11-21",
                "drop-old": "2026-11-20",
                "arch-keep": "2026-11-21",
                "arch-drop": "2026-11-20",
                "linked-old-date": "2026-11-01",
            }
            kept_ids = {it["articleId"] for it in kept_board + kept_archive}
            kept_ids.add("linked-old-date")
            dropped_ids = {"drop-old", "arch-drop"}
            drop_stored_articles(dropped_ids, kept_ids, articles, dates)
            drop_unlinked_old_articles(articles, kept_ids, dates, keep_from)

            assert "drop-old" not in articles
            assert "arch-drop" not in articles
            assert not (articles_dir / "drop-old.html").exists()
            assert not (articles_dir / "arch-drop.html").exists()
            assert "keep-today" in articles and (articles_dir / "keep-today.html").exists()
            assert "keep-month" in articles and (articles_dir / "keep-month.html").exists()
            assert "arch-keep" in articles and (articles_dir / "arch-keep.html").exists()
            assert "linked-old-date" in articles
            assert (articles_dir / "linked-old-date.html").exists()
            assert "leftover-old" not in articles
            assert not (articles_dir / "leftover-old.html").exists()
            assert "leftover-keep" in articles
            assert (articles_dir / "leftover-keep.html").exists()
            assert "leftover-undated" in articles
            assert (articles_dir / "leftover-undated.html").exists()
    finally:
        ROOT = original_root
        NEWS_KEEP_FROM = None

    old_listing = """
    <article>
      <h2 class="cs-entry__title"><a href="https://www.newmobilelife.com/2026/12/24/old-card/">舊版標題</a></h2>
      <img data-lazy-src="https://www.newmobilelife.com/wp-content/uploads/2026/12/old-768x403.jpg">
      <div class="cs-entry__excerpt">舊版摘要文字。</div>
    </article>
    """
    new_listing = """
    <article class="card">
      <div class="thumb"><img src="https://www.newmobilelife.com/wp-content/uploads/2026/12/hero-768x403.jpg" alt=""></div>
      <p class="chip">新聞</p>
      <h2><a href="https://www.newmobilelife.com/2026/12/26/nested-card/"><span class="ph">前半標題</span>　<span class="ph">後半標題</span></a></h2>
      <time datetime="2026-12-26">2026-12-26</time>
    </article>
    <article class="card">
      <div class="thumb"><img src="data:image/svg+xml,placeholder" data-lazy-src="https://www.newmobilelife.com/wp-content/uploads/2026/12/lazy-768x403.jpg"></div>
      <h2><a href="https://www.newmobilelife.com/2026/12/26/plain-card/">純文字標題限時免費</a></h2>
      <time datetime="2026-12-26">2026-12-26</time>
    </article>
    """
    old_items = parse_nml(old_listing, date(2026, 12, 26))
    assert len(old_items) == 1
    assert old_items[0]["title"] == "舊版標題"
    assert old_items[0]["isoDate"] == "2026-12-24"
    assert old_items[0]["summary"] == "舊版摘要文字。"
    assert old_items[0]["img"].endswith("/old.jpg")
    new_items = parse_nml(new_listing, date(2026, 12, 26))
    assert [it["title"] for it in new_items] == ["前半標題 後半標題", "純文字標題限時免費"]
    assert [it["isoDate"] for it in new_items] == ["2026-12-26", "2026-12-26"]
    assert new_items[0]["img"].endswith("/hero.jpg")
    assert new_items[1]["img"].endswith("/lazy.jpg")
    assert parse_nml("<article><p>no title</p></article>", date(2026, 12, 26)) == []

    NEWS_KEEP_FROM = news_keep_from(date(2026, 12, 26))
    kept = nml_from_existing(
        {
            "sections": [
                {
                    "label": "限時情報王",
                    "kind": "external",
                    "items": [
                        {
                            "title": "keep nml",
                            "sourceUrl": "https://www.newmobilelife.com/2026/12/24/keep/",
                            "isoDate": "2026-12-24",
                        },
                        {
                            "title": "drop nml",
                            "sourceUrl": "https://www.newmobilelife.com/2026/11/20/drop/",
                            "isoDate": "2026-11-20",
                        },
                    ],
                },
                {
                    "label": APP_LABEL,
                    "kind": "app",
                    "items": [
                        {
                            "title": "keep app 限時免費",
                            "sourceUrl": "https://www.newmobilelife.com/2026/12/25/app/",
                            "isoDate": "2026-12-25",
                        }
                    ],
                },
            ]
        }
    )
    NEWS_KEEP_FROM = None
    assert [it["title"] for it in kept] == ["keep nml", "keep app 限時免費"]

    link_listing = """
    <div class="story">
      <a href="https://www.newmobilelife.com/2026/12/26/generic-card/">通用列表標題不靠 article 卡片</a>
    </div>
    """
    link_items = parse_nml(link_listing, date(2026, 12, 26))
    assert len(link_items) == 1
    assert link_items[0]["title"] == "通用列表標題不靠 article 卡片"
    assert link_items[0]["isoDate"] == "2026-12-26"

    nml_rss = """
    <rss><channel>
      <item>
        <title>RSS 標題限時免費</title>
        <link>https://www.newmobilelife.com/2026/12/26/rss-card/</link>
        <pubDate>Sat, 26 Dec 2026 06:00:00 +0000</pubDate>
        <description>RSS 摘要文字。</description>
      </item>
    </channel></rss>
    """
    rss_items = parse_nml_feed(nml_rss, date(2026, 12, 26))
    assert len(rss_items) == 1
    assert rss_items[0]["title"] == "RSS 標題限時免費"
    assert rss_items[0]["isoDate"] == "2026-12-26"

    pcm_rss = """
    <rss><channel>
      <item>
        <title>昨日 PCM 標題</title>
        <link>https://www.pcmarket.com.hk/yesterday-story/</link>
        <pubDate>Sat, 26 Dec 2026 06:00:00 +0000</pubDate>
        <description>昨日摘要。</description>
      </item>
      <item>
        <title>舊評測標題</title>
        <link>https://www.pcmarket.com.hk/old-review/</link>
        <pubDate>Wed, 24 Dec 2026 06:00:00 +0000</pubDate>
        <description>舊評測摘要。</description>
      </item>
    </channel></rss>
    """
    pcm_parsed = parse_pcm_feed(pcm_rss, date(2026, 12, 27))
    assert [it["isoDate"] for it in pcm_parsed] == ["2026-12-26", "2026-12-24"]
    today = date(2026, 12, 27)
    NEWS_KEEP_FROM = news_keep_from(today)
    assert pcm_item_in_latest_window(pcm_parsed[0], today)
    assert not pcm_item_in_latest_window(pcm_parsed[1], today)
    kept_pcm = pcm_from_existing(
        {
            "sections": [
                {
                    "label": "今日要聞",
                    "kind": "wire",
                    "items": [
                        {
                            "title": "not pcm",
                            "sourceUrl": "https://example.com/wire",
                            "isoDate": "2026-12-26",
                        }
                    ],
                }
            ],
            "old": [
                {
                    "title": "昨日 PCM 標題",
                    "sourceUrl": "https://www.pcmarket.com.hk/yesterday-story/",
                    "isoDate": "2026-12-26",
                    "kind": "pcm",
                    "board": PCM_LABEL,
                },
                {
                    "title": "舊評測標題",
                    "sourceUrl": "https://www.pcmarket.com.hk/old-review/",
                    "isoDate": "2026-12-24",
                    "kind": "pcm",
                    "board": PCM_LABEL,
                },
            ],
        },
        today,
    )
    NEWS_KEEP_FROM = None
    assert [it["title"] for it in kept_pcm] == ["昨日 PCM 標題"]
    live_only_reviews = [pcm_parsed[1]]
    assert not [it for it in live_only_reviews if pcm_item_in_latest_window(it, today)]

    agent_daily = """
【模型发布/更新】
1. [模型標題](https://aihot.news/items/modelone) · 示例源
   模型摘要。
【今日看点】
- [看點標題](https://aihot.news/items/flashone) · 示例源
  看點摘要。
"""
    agent_items = parse_aihot_agent_daily(agent_daily, "2026-12-26")
    assert [it["title"] for it in agent_items["模型发布/更新"]] == ["模型標題"]
    assert [it["title"] for it in agent_items["快讯"]] == ["看點標題"]

    daily_rss = """
    <rss><channel><item>
      <link>https://aihot.news/daily/2026-12-26</link>
      <description>&lt;p&gt;&lt;strong&gt;论文研究&lt;/strong&gt;&lt;/p&gt;&lt;ul&gt;&lt;li&gt;&lt;a href="https://aihot.news/items/paperone"&gt;論文標題&lt;/a&gt;&lt;/li&gt;&lt;/ul&gt;</description>
    </item></channel></rss>
    """
    daily_items = parse_aihot_daily_rss(daily_rss, "2026-12-26")
    assert [it["title"] for it in daily_items["论文研究"]] == ["論文標題"]

    selected = """
    <rss><channel><item>
      <title>選讀標題</title>
      <link>https://aihot.news/items/feedone</link>
      <category>AI 模型</category>
      <pubDate>Sat, 26 Dec 2026 07:18:29 GMT</pubDate>
      <description>選讀摘要。 &lt;a href="https://example.com/orig"&gt;阅读原文&lt;/a&gt;</description>
    </item></channel></rss>
    """
    feed_items = parse_aihot_selected_feed(selected, date(2026, 12, 26))
    assert [it["title"] for it in feed_items["模型发布/更新"]] == ["選讀標題"]
    assert feed_items["模型发布/更新"][0]["isoDate"] == "2026-12-26"

    tip_html = """
    <section id="s-tip"><article>
      <h2><a href="/items/tipone">技巧標題</a></h2>
    </article></section>
    """
    tip_items = parse_aihot(tip_html, "2026-12-26")
    assert [it["title"] for it in tip_items["技巧与观点"]] == ["技巧標題"]
    print("self-test ok")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "self-test":
        self_test()
    else:
        main()
