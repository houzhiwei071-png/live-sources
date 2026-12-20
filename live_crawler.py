#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
各国直播源自动爬虫（独立脚本，零依赖，只用 Python 标准库）

干什么：
  1. 从公开种子源抓取直播频道清单（默认 iptv-org 全球公开源，按国家分组）
  2. 解析台名 / 国家 / 分类 / 台标 / Referer / User-Agent，去重
  3. 并发验活：请求 m3u8 清单并拉第一个分片，区分 通 / 可能地域锁 / 死链
  4. 按国家输出 .m3u（Rove / TVBox / VLC 都能吃）+ .txt（TVBox 格式）+ 报告

用法示例：
  python3 live_crawler.py                      # 全部国家 + 验活（频道多，耗时较长）
  python3 live_crawler.py --no-check           # 全部国家，不验活，秒出
  python3 live_crawler.py --countries cn,us,jp,uk,kr,tw,hk
  python3 live_crawler.py --countries cn --limit 50          # 每国最多 50 条（试跑）
  python3 live_crawler.py --seed https://example.com/list.m3u --seed ./my.m3u
  python3 live_crawler.py --workers 64 --timeout 6 --out output

说明：
  - 只抓公开可访问的直播流，不破解付费/DRM 频道。
  - 验活结果取决于运行机器的网络位置：境外机器测不通的国内台，
    在国内宽带上可能好好的。所以 401/403/451 只标「可能地域锁」排后面，
    不直接删；真正死链进 dead.m3u，不进正式清单。
"""

import argparse
import concurrent.futures
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SEED = "https://iptv-org.github.io/iptv/index.country.m3u"
COUNTRY_SEED = "https://iptv-org.github.io/iptv/countries/{code}.m3u"

# 国内直播种子源（2026-12-14 实测：能抓、条数、最近更新、抽样验活）
# iptv-org 的中国台只有 164 条且偏地方台，国内台主要靠这几个社区源补：
CN_SEEDS = [
    # zyq1120/iptv-4k：真 4K（3840x2160）频道，作者每日 ffprobe 验证；
    # 2026-12-20 实测湖南卫视(mgtv HEVC)/河北卫视均为 3840x2160
    "https://raw.githubusercontent.com/zyq1120/iptv-4k/main/4k.m3u",
    # best-fan/iptv-sources：501 条，每日自动采集验证，2026-12-12 更新，央视+卫视
    "https://raw.githubusercontent.com/best-fan/iptv-sources/master/cn_all.m3u8",
    # suxuang/myIPTV：1226 条，2026-12-10 更新，央视/卫视/地方/港澳台/咪咕都有
    "https://raw.githubusercontent.com/suxuang/myIPTV/refs/heads/main/ipv4.m3u",
    # Guovin/iptv-api：473 条，自动测速生成；文件停在 2026-08-27，
    # 但抽样 24 条通 20 条，线路质量反而最好，保留
    "https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/ipv4/result.m3u",
    # hujingguang/ChinaIPTV：73 条，2026-12-13 更新，抽样通 16/24
    "https://raw.githubusercontent.com/hujingguang/ChinaIPTV/main/cnTV_AutoUpdate.m3u8",
    # Kimentanm/aptv：120 条，2026-11-07 更新，央视/卫视/4K
    "https://raw.githubusercontent.com/Kimentanm/aptv/master/m3u/iptv.m3u",
    # YueChan/Live：96 条，2026-12-09 更新；境外网络抽样全超时，
    # 多半是国内 IP 源只对国内通，家里跑验活才测得准
    "https://raw.githubusercontent.com/YueChan/Live/refs/heads/main/IPTV.m3u",
]
# IPv6 国内源：文件都停在 2025 年，且 2025 年起多数 IPv6 源锁本省，
# 默认不加，--cn-ipv6 才带上（家里有 IPv6 且想试再开）
CN_IPV6_SEEDS = [
    "https://raw.githubusercontent.com/suxuang/myIPTV/refs/heads/main/ipv6.m3u",
    "https://live.fanmingming.cn/tv/m3u/ipv6.m3u",
]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# 国家代码 -> (英文名, 中文名)。iptv-org 英国用 uk 不用 gb。
COUNTRIES = {
    "cn": ("China", "中国"), "hk": ("Hong Kong", "香港"), "tw": ("Taiwan", "台湾"),
    "mo": ("Macau", "澳门"), "us": ("United States", "美国"), "uk": ("United Kingdom", "英国"),
    "jp": ("Japan", "日本"), "kr": ("South Korea", "韩国"), "kp": ("North Korea", "朝鲜"),
    "in": ("India", "印度"), "th": ("Thailand", "泰国"), "vn": ("Vietnam", "越南"),
    "my": ("Malaysia", "马来西亚"), "sg": ("Singapore", "新加坡"), "id": ("Indonesia", "印度尼西亚"),
    "ph": ("Philippines", "菲律宾"), "au": ("Australia", "澳大利亚"), "nz": ("New Zealand", "新西兰"),
    "ca": ("Canada", "加拿大"), "mx": ("Mexico", "墨西哥"), "br": ("Brazil", "巴西"),
    "ar": ("Argentina", "阿根廷"), "cl": ("Chile", "智利"), "co": ("Colombia", "哥伦比亚"),
    "pe": ("Peru", "秘鲁"), "de": ("Germany", "德国"), "fr": ("France", "法国"),
    "it": ("Italy", "意大利"), "es": ("Spain", "西班牙"), "pt": ("Portugal", "葡萄牙"),
    "nl": ("Netherlands", "荷兰"), "be": ("Belgium", "比利时"), "ch": ("Switzerland", "瑞士"),
    "at": ("Austria", "奥地利"), "pl": ("Poland", "波兰"), "cz": ("Czech Republic", "捷克"),
    "sk": ("Slovakia", "斯洛伐克"), "hu": ("Hungary", "匈牙利"), "ro": ("Romania", "罗马尼亚"),
    "bg": ("Bulgaria", "保加利亚"), "gr": ("Greece", "希腊"), "tr": ("Turkey", "土耳其"),
    "ru": ("Russia", "俄罗斯"), "ua": ("Ukraine", "乌克兰"), "by": ("Belarus", "白俄罗斯"),
    "se": ("Sweden", "瑞典"), "no": ("Norway", "挪威"), "dk": ("Denmark", "丹麦"),
    "fi": ("Finland", "芬兰"), "ie": ("Ireland", "爱尔兰"), "is": ("Iceland", "冰岛"),
    "ae": ("United Arab Emirates", "阿联酋"), "sa": ("Saudi Arabia", "沙特阿拉伯"),
    "qa": ("Qatar", "卡塔尔"), "kw": ("Kuwait", "科威特"), "il": ("Israel", "以色列"),
    "ir": ("Iran", "伊朗"), "iq": ("Iraq", "伊拉克"), "eg": ("Egypt", "埃及"),
    "za": ("South Africa", "南非"), "ng": ("Nigeria", "尼日利亚"), "ke": ("Kenya", "肯尼亚"),
    "pk": ("Pakistan", "巴基斯坦"), "bd": ("Bangladesh", "孟加拉国"), "lk": ("Sri Lanka", "斯里兰卡"),
    "np": ("Nepal", "尼泊尔"), "mm": ("Myanmar", "缅甸"), "kh": ("Cambodia", "柬埔寨"),
    "la": ("Laos", "老挝"), "mn": ("Mongolia", "蒙古"), "kz": ("Kazakhstan", "哈萨克斯坦"),
    "do": ("Dominican Republic", "多米尼加"), "bo": ("Bolivia", "玻利维亚"),
    "ec": ("Ecuador", "厄瓜多尔"), "ve": ("Venezuela", "委内瑞拉"),
    "py": ("Paraguay", "巴拉圭"), "hn": ("Honduras", "洪都拉斯"),
    "cr": ("Costa Rica", "哥斯达黎加"), "gt": ("Guatemala", "危地马拉"),
    "uy": ("Uruguay", "乌拉圭"), "rs": ("Serbia", "塞尔维亚"),
    "sv": ("El Salvador", "萨尔瓦多"), "lb": ("Lebanon", "黎巴嫩"),
    "mk": ("North Macedonia", "北马其顿"), "md": ("Moldova", "摩尔多瓦"),
    "hr": ("Croatia", "克罗地亚"), "pa": ("Panama", "巴拿马"),
    "ht": ("Haiti", "海地"), "pr": ("Puerto Rico", "波多黎各"),
    "ug": ("Uganda", "乌干达"), "af": ("Afghanistan", "阿富汗"),
    "al": ("Albania", "阿尔巴尼亚"), "ee": ("Estonia", "爱沙尼亚"),
    "lv": ("Latvia", "拉脱维亚"), "lt": ("Lithuania", "立陶宛"),
    "si": ("Slovenia", "斯洛文尼亚"), "ba": ("Bosnia and Herzegovina", "波黑"),
    "me": ("Montenegro", "黑山"), "cy": ("Cyprus", "塞浦路斯"),
    "mt": ("Malta", "马耳他"), "lu": ("Luxembourg", "卢森堡"),
    "ge": ("Georgia", "格鲁吉亚"), "am": ("Armenia", "亚美尼亚"),
    "az": ("Azerbaijan", "阿塞拜疆"), "uz": ("Uzbekistan", "乌兹别克斯坦"),
    "tj": ("Tajikistan", "塔吉克斯坦"), "tm": ("Turkmenistan", "土库曼斯坦"),
    "kg": ("Kyrgyzstan", "吉尔吉斯斯坦"),
    "jo": ("Jordan", "约旦"), "sy": ("Syria", "叙利亚"), "ye": ("Yemen", "也门"),
    "om": ("Oman", "阿曼"), "bh": ("Bahrain", "巴林"), "ps": ("Palestine", "巴勒斯坦"),
    "dz": ("Algeria", "阿尔及利亚"), "ma": ("Morocco", "摩洛哥"),
    "tn": ("Tunisia", "突尼斯"), "ly": ("Libya", "利比亚"), "sd": ("Sudan", "苏丹"),
    "et": ("Ethiopia", "埃塞俄比亚"), "gh": ("Ghana", "加纳"),
    "ci": ("Ivory Coast", "科特迪瓦"), "cm": ("Cameroon", "喀麦隆"),
    "ao": ("Angola", "安哥拉"), "mz": ("Mozambique", "莫桑比克"),
    "tz": ("Tanzania", "坦桑尼亚"), "sn": ("Senegal", "塞内加尔"),
    "cu": ("Cuba", "古巴"), "jm": ("Jamaica", "牙买加"),
    "tt": ("Trinidad and Tobago", "特立尼达和多巴哥"),
    "ni": ("Nicaragua", "尼加拉瓜"), "bz": ("Belize", "伯利兹"),
    "gy": ("Guyana", "圭亚那"), "sr": ("Suriname", "苏里南"),
    "fj": ("Fiji", "斐济"), "pg": ("Papua New Guinea", "巴布亚新几内亚"),
    "bn": ("Brunei", "文莱"), "bt": ("Bhutan", "不丹"),
    "mv": ("Maldives", "马尔代夫"), "int": ("International", "国际"),
}
EN_TO_CODE = {en.lower(): code for code, (en, _zh) in COUNTRIES.items()}
# iptv-org 分组名与上表英文名不完全一致的别名
EN_TO_CODE.update({
    "korea": "kr", "korea, south": "kr", "united states of america": "us",
    "usa": "us", "great britain": "uk", "hong kong sar": "hk",
    "taiwan, province of china": "tw", "viet nam": "vn", "czechia": "cz",
    "türkiye": "tr", "turkiye": "tr", "russian federation": "ru",
})


@dataclass
class Channel:
    name: str
    url: str
    country_code: str = ""        # cn / us / ...，未知为空
    country_label: str = "其他"    # 输出用的分组名，如「中国」
    category: str = ""
    logo: str = ""
    tvg_id: str = ""
    referrer: str = ""
    user_agent: str = ""
    status: str = "unchecked"     # ok / blocked / dead / unchecked
    latency_ms: int = -1
    detail: str = ""


# ---------------------------------------------------------------- 抓取与解析

def fetch_text(url: str, timeout: int = 30) -> str:
    if not url.startswith(("http://", "https://")):      # 本地文件种子
        return Path(url).read_text(encoding="utf-8", errors="ignore")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return raw.decode("utf-8", errors="ignore")


ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')

# 各国内种子分组名不统一（📡卫视频道 / 卫视台 / 卫视…），归一化后再输出
CATEGORY_ALIAS = {
    "卫视频道": "卫视", "卫视台": "卫视", "卫视IPV4": "卫视",
    "央视频道": "央视", "央视台": "央视", "央视IPV4": "央视", "央视高清": "央视",
    "港澳台频道": "港澳台", "Undefined": "其他", "General": "综合",
    "News": "新闻", "Religious": "宗教", "Entertainment": "娱乐",
    "Movies": "电影", "Sports": "体育", "Kids": "少儿", "Music": "音乐",
    "Documentary": "纪录片", "Education": "教育", "Local": "地方",
    "Lifestyle": "生活", "Series": "电视剧", "Animation": "动画",
    "Comedy": "喜剧", "Culture": "文化", "Science": "科技",
}
CATEGORY_ORDER = ["央视", "卫视", "真4K频道", "4K频道", "港澳台", "地方", "新闻", "体育", "电影",
                  "电视剧", "少儿", "动画", "纪录片", "音乐", "综合", "其他"]


def normalize_name(name: str) -> str:
    """统一台名，让同一台的多条线路同名，播放器里才能换线：
    CCTV1 / CCTV-1综合 / CCTV-1 (720p) / CCTV-1 HD -> CCTV-1
    湖南卫视高清 / 湖南卫视 HD -> 湖南卫视"""
    n = (name or "").strip()
    n = re.sub(r"\s*[\(\[【][^\)\]】]*[\)\]】]\s*$", "", n)      # 去尾部 (720p) [Geo-blocked]
    m = re.match(r"(?i)^CCTV[-\s]?(\d+\+?|4K|8K)(.*)$", n)
    if m:
        suffix = m.group(2).strip(" -")
        # CCTV-4 欧洲/美洲是不同信号，保留；综合/财经等栏目名去掉
        if suffix in ("欧洲", "美洲", "中文国际"):
            return f"CCTV-{m.group(1).upper()}{suffix}"
        return f"CCTV-{m.group(1).upper()}"
    n = re.sub(r"\s*(HD|高清|标清|超清|蓝光)$", "", n, flags=re.I)
    return n.strip()


def normalize_category(category: str) -> str:
    # 去掉分组名开头的 emoji/符号，如「📡卫视频道」「☘️浙江频道」
    cat = re.sub(r"^[^\w\u4e00-\u9fff]+", "", category or "").strip()
    return CATEGORY_ALIAS.get(cat, cat)


def split_extinf(line: str):
    """#EXTINF:-1 tvg-id=".." group-title="..",台名 -> (attrs dict, 台名)"""
    in_quote = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif ch == "," and not in_quote:
            head, name = line[:i], line[i + 1:].strip()
            return dict(ATTR_RE.findall(head)), name
    return dict(ATTR_RE.findall(line)), ""


def parse_m3u(text: str, country_code: str = "") -> list:
    """解析一份 m3u。country_code 非空时整份清单都算该国（分类在 group-title 里）；
    为空时按 group-title 当国家名（iptv-org index.country 的格式）。"""
    channels, pending = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            attrs, name = split_extinf(line)
            group = attrs.get("group-title", "").strip()
            if country_code:
                code = country_code
                label = COUNTRIES.get(code, (code.upper(), code.upper()))[1]
                category = group
            else:
                code = EN_TO_CODE.get(group.lower(), "")
                label = COUNTRIES[code][1] if code in COUNTRIES else (group or "其他")
                category = ""
            name = normalize_name(name)
            category = normalize_category(category)
            # 纠正种子源分组错误：卫视台不进央视组，CCTV 不进卫视组
            if name.endswith("卫视") and category == "央视":
                category = "卫视"
            elif name.startswith("CCTV") and category == "卫视":
                category = "央视"
            pending = Channel(
                name=name or "未命名", url="", country_code=code,
                country_label=label, category=category,
                logo=attrs.get("tvg-logo", ""), tvg_id=attrs.get("tvg-id", ""),
            )
        elif line.startswith("#EXTVLCOPT:") and pending is not None:
            opt = line[len("#EXTVLCOPT:"):]
            if opt.startswith("http-referrer="):
                pending.referrer = opt.split("=", 1)[1].strip()
            elif opt.startswith("http-user-agent="):
                pending.user_agent = opt.split("=", 1)[1].strip()
        elif line.startswith("#EXTHTTP:") and pending is not None:
            try:
                headers = json.loads(line[len("#EXTHTTP:"):])
                pending.referrer = headers.get("Referer", pending.referrer)
                pending.user_agent = headers.get("User-Agent", pending.user_agent)
            except (ValueError, AttributeError):
                pass
        elif line.startswith("#"):
            continue
        elif pending is not None:
            pending.url = line
            # 实测真 4K（3840x2160）的线路单独成组，台名补 4K 后缀与普通线区分
            # 湖南卫视 mgtv 线虽 3840 但码率仅约 0.7Mbps，画面糊成马赛克，不入真4K
            if any(k in line for k in ("hebtv.com/live/live101",
                                       "hebtv.com:443/live/live101", "csztv4k")):
                if not pending.name.upper().endswith("4K"):
                    pending.name += "4K"
                if pending.name == "河北4K":
                    pending.name = "河北卫视4K"
                pending.category = "真4K频道"
            channels.append(pending)
            pending = None
    return channels


# ---------------------------------------------------------------- 验活

def http_get(url: str, headers: dict, timeout: float, limit: int = 65536,
             insecure: bool = False):
    req = urllib.request.Request(url, headers=headers)
    ctx = ssl._create_unverified_context() if insecure else None
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.status, resp.geturl(), resp.read(limit)


def check_one(ch: Channel, timeout: float, insecure: bool = False) -> Channel:
    headers = {"User-Agent": ch.user_agent or UA}
    if ch.referrer:
        headers["Referer"] = ch.referrer
    start = time.time()
    try:
        status, final_url, body = http_get(ch.url, headers, timeout, insecure=insecure)
        text = body.decode("utf-8", errors="ignore")
        if "<MPD" in text[:2000]:                       # DASH 流，清单在就算通
            ch.status, ch.detail = "ok", "dash"
        elif "#EXTM3U" in text or "#EXT-X-" in text:    # HLS：再拉一层分片确认
            ch.status, ch.detail = check_hls(final_url, text, headers, timeout, insecure)
        elif status == 200 and body:                    # 直连流（flv/ts/mp4 等）
            ch.status, ch.detail = "ok", "direct"
        else:
            ch.status, ch.detail = "dead", f"http {status} 非清单"
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 451):
            ch.status, ch.detail = "blocked", f"http {e.code} 可能地域锁/要头"
        else:
            ch.status, ch.detail = "dead", f"http {e.code}"
    except Exception as e:                              # 超时/DNS/证书/连接重置
        ch.status, ch.detail = "dead", type(e).__name__
    ch.latency_ms = int((time.time() - start) * 1000)
    return ch


def check_hls(base_url: str, playlist: str, headers: dict, timeout: float,
              insecure: bool):
    """主清单 -> 取第一个子清单 -> 取第一个分片，能拉到才算真通。"""
    lines = [ln.strip() for ln in playlist.splitlines() if ln.strip()]
    # 主清单（含 #EXT-X-STREAM-INF）先下钻一层
    if any(ln.startswith("#EXT-X-STREAM-INF") for ln in lines):
        variant = next((ln for ln in lines if not ln.startswith("#")), "")
        if not variant:
            return "dead", "主清单无子流"
        try:
            _s, final_url, body = http_get(
                urllib.parse.urljoin(base_url, variant), headers, timeout,
                insecure=insecure)
        except urllib.error.HTTPError as e:
            return ("blocked" if e.code in (401, 403, 451) else "dead"), f"子清单 http {e.code}"
        except Exception as e:
            return "dead", f"子清单 {type(e).__name__}"
        base_url, playlist = final_url, body.decode("utf-8", errors="ignore")
        lines = [ln.strip() for ln in playlist.splitlines() if ln.strip()]
    segment = next((ln for ln in lines if not ln.startswith("#")), "")
    if not segment:
        return "dead", "清单无分片"
    seg_headers = dict(headers, Range="bytes=0-4095")
    try:
        _s, _u, body = http_get(urllib.parse.urljoin(base_url, segment),
                                seg_headers, timeout, limit=8192, insecure=insecure)
        return ("ok", "hls") if body else ("dead", "分片为空")
    except urllib.error.HTTPError as e:
        # 分片 403 多半是地域锁/防盗链，清单本身是活的，降权不删
        return ("blocked" if e.code in (401, 403, 451) else "dead"), f"分片 http {e.code}"
    except Exception as e:
        return "dead", f"分片 {type(e).__name__}"


RETRYABLE = ("Timeout", "URLError", "Connection", "RemoteDisconnected",
             "SSLError", "BrokenPipe", "OSError")


def _check_pass(channels: list, workers: int, timeout: float, insecure: bool,
                label: str):
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(check_one, ch, timeout, insecure) for ch in channels]
        for fut in concurrent.futures.as_completed(futures):
            fut.result()
            done += 1
            if done % 100 == 0 or done == len(channels):
                print(f"\r{label} {done}/{len(channels)}", end="", flush=True)
    print()


def check_all(channels: list, workers: int, timeout: float, insecure: bool,
              retries: int = 1):
    _check_pass(channels, workers, timeout, insecure, "验活进度")
    for attempt in range(retries):
        # 并发太高/网络抖动会把活台误判成超时死链：这类降并发重试一遍，
        # 明确回 404/410 的不重试。
        retry = [c for c in channels if c.status == "dead"
                 and any(k in c.detail for k in RETRYABLE)]
        if not retry:
            break
        print(f"超时类死链 {len(retry)} 条，降并发重试（第 {attempt + 1} 轮）…")
        _check_pass(retry, max(4, workers // 2), timeout, insecure, "重试进度")


# ---------------------------------------------------------------- 输出

def slug(label: str, code: str) -> str:
    if code:
        return code
    s = re.sub(r"[^0-9A-Za-z]+", "-", label).strip("-").lower()
    return s or "other"


def _natural_key(name: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)]


def _category_key(ch: Channel):
    cat = ch.category or ch.country_label
    order = CATEGORY_ORDER.index(cat) if cat in CATEGORY_ORDER else len(CATEGORY_ORDER)
    rank = {"ok": 0, "unchecked": 0, "blocked": 1, "dead": 2}[ch.status]
    # tsfile 线音频多为 MP2（实测 8/10），Rove 等播放器默认不选/解不了要手动点音轨；
    # gitv/gslb//live/ 线音频多为 AAC。同台线路把 tsfile 排后面，默认线就有声。
    audio_penalty = 1 if "tsfile" in ch.url else 0
    return (order, cat, _natural_key(ch.name), audio_penalty, rank,
            ch.latency_ms if ch.latency_ms >= 0 else 10**9)


EPG_URL = "https://live.fanmingming.cn/e.xml"
# 台标走 jsDelivr 镜像：fanmingming 原域名在部分网络/播放器里加载不出来，
# jsDelivr 与订阅链接同域名，能拉到源就能拉到台标
LOGO_BASE = "https://cdn.jsdelivr.net/gh/fanmingming/live@main/tv"


def cn_tvg_id(name: str) -> str:
    """节目单 id：EPG 里央视写作 CCTV1（无横线），卫视用台名。"""
    m = re.match(r"^CCTV-(\d+\+?|4K|8K)(.*)$", name)
    if m:
        return f"CCTV{m.group(1)}{m.group(2)}"
    return name


def cn_logo(name: str, fallback: str) -> str:
    """台标换彩色版：种子源自带的多是白字台标，浅色界面上看不见。
    fanmingming 台标库央视/卫视都有彩色版（凤凰卫视没有，保留原台标）。"""
    if re.match(r"^CCTV-\d", name) or re.match(r"^CCTV-(4K|8K)", name):
        return f"{LOGO_BASE}/{cn_tvg_id(name)}.png"
    if name.endswith("卫视") and name != "凤凰卫视":
        return f"{LOGO_BASE}/{name}.png"
    return fallback


def write_m3u(path: Path, channels: list, group_by_country: bool = True,
              epg: bool = False):
    if not group_by_country:
        channels = sorted(channels, key=_category_key)
    lines = [f'#EXTM3U x-tvg-url="{EPG_URL}"' if epg else "#EXTM3U"]
    for ch in channels:
        # 单国文件按分类分组（央视/卫视/地方…），全球总表按国家分组
        group = ch.country_label if group_by_country else (ch.category or ch.country_label)
        name = ch.name
        if ch.status == "blocked":
            name += " [可能地域锁]"
        tvg_id, logo = ch.tvg_id, ch.logo
        if ch.country_code == "cn":
            tvg_id = cn_tvg_id(ch.name)
            logo = cn_logo(ch.name, ch.logo)
        lines.append(
            f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" '
            f'group-title="{group}",{name}')
        if ch.referrer:
            lines.append(f"#EXTVLCOPT:http-referrer={ch.referrer}")
        if ch.user_agent:
            lines.append(f"#EXTVLCOPT:http-user-agent={ch.user_agent}")
        lines.append(ch.url)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_txt(path: Path, by_country: dict):
    """TVBox txt 格式：国家,#genre# 后跟 台名,地址。注意 txt 带不了 Referer/UA。"""
    lines = []
    for label, chans in by_country.items():
        lines.append(f"{label},#genre#")
        for ch in chans:
            name = ch.name.replace(",", "，")
            if ch.status == "blocked":
                name += " [可能地域锁]"
            lines.append(f"{name},{ch.url}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_txt_grouped(path: Path, channels: list):
    """单国 txt：按分类（央视/卫视/地方…）分 genre。"""
    groups = {}
    for ch in sorted(channels, key=_category_key):
        groups.setdefault(ch.category or ch.country_label, []).append(ch)
    write_txt(path, groups)


# ---------------------------------------------------------------- 主流程

def main() -> int:
    ap = argparse.ArgumentParser(description="各国直播源自动爬虫")
    ap.add_argument("--countries", default="",
                    help="只抓这些国家，逗号分隔，如 cn,us,jp,uk；不填=全部国家")
    ap.add_argument("--seed", action="append", default=[],
                    help="额外种子 m3u 地址或本地文件，可重复")
    ap.add_argument("--seeds-file", default="",
                    help="种子清单文件，一行一个 m3u 地址（# 开头为注释）")
    ap.add_argument("--no-cn-seeds", action="store_true",
                    help="不加内置国内直播种子源（默认加，补央视/卫视/地方台）")
    ap.add_argument("--cn-ipv6", action="store_true",
                    help="额外加国内 IPv6 种子源（多锁本省，家里有 IPv6 再开）")
    ap.add_argument("--keep-paid", action="store_true",
                    help="保留分组名带「付费」的频道（默认剔除）")
    ap.add_argument("--keep-multicast", action="store_true",
                    help="保留 rtp:// udp:// 组播源（默认剔除：组播只在运营商内网能播，"
                         "普通宽带/手机上必死）")
    ap.add_argument("--no-check", action="store_true", help="不验活，直接出清单")
    ap.add_argument("--workers", type=int, default=24,
                    help="验活并发（默认 24；太高会把活台挤成超时误判）")
    ap.add_argument("--timeout", type=float, default=10,
                    help="单次请求超时秒（默认 10，一条台要请求 2~3 次）")
    ap.add_argument("--retries", type=int, default=1,
                    help="超时类死链降并发重试轮数（默认 1）")
    ap.add_argument("--limit", type=int, default=0, help="每国最多保留条数，0=不限（试跑用）")
    ap.add_argument("--max-lines", type=int, default=0,
                    help="同一台名最多保留几条线路，0=不限（国内源同台线路很多，验活前可设 3 瘦身）")
    ap.add_argument("--insecure", action="store_true", help="验活时忽略证书错误")
    ap.add_argument("--out", default="output", help="输出目录（默认 output）")
    args = ap.parse_args()

    seeds = []   # (地址, 国家代码或 "")
    codes = []
    if args.countries:
        for code in [c.strip().lower() for c in args.countries.split(",") if c.strip()]:
            if code == "gb":
                code = "uk"
            codes.append(code)
            seeds.append((COUNTRY_SEED.format(code=code), code))
    else:
        seeds.append((DEFAULT_SEED, ""))
    if not args.no_cn_seeds and (not codes or "cn" in codes):
        cn_seeds = [(url, "cn") for url in CN_SEEDS]
        if args.cn_ipv6:
            cn_seeds += [(url, "cn") for url in CN_IPV6_SEEDS]
        # 国内种子排最前：去重保留先到者，央视/卫视的靠前线路用国内源验证过的，
        # 不用 iptv-org 里那些境外中继的旧线路打头
        seeds = cn_seeds + seeds
    for s in args.seed:
        seeds.append((s, ""))
    if args.seeds_file:
        for ln in Path(args.seeds_file).read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                seeds.append((ln, ""))

    all_channels, seen_urls = [], set()
    for url, code in seeds:
        print(f"抓取种子: {url}")
        try:
            chans = parse_m3u(fetch_text(url), country_code=code)
        except Exception as e:
            print(f"  ! 抓取失败（{type(e).__name__}: {e}），跳过")
            continue
        # 剔除伪频道（更新时间）和付费分组
        # 4K8K频道分组用户实机全线 404（2026-12-20），整组剔除；
        # 咪咕分组（第三方中转域名）用户实机全线转圈、云机抽测 403/超时，同剔除
        chans = [c for c in chans if "更新时间" not in c.category
                 and c.category not in ("4K8K频道", "咪咕央视", "咪咕赛事",
                                        "备用频道")
                 and not c.name.startswith("咪咕")
                 and "HNWSZGST" not in c.url
                 and (args.keep_paid or "付费" not in c.category)
                 and (args.keep_multicast
                      or not c.url.lower().startswith(("rtp://", "udp://")))]
        new = [c for c in chans if c.url not in seen_urls]
        seen_urls.update(c.url for c in new)
        all_channels.extend(new)
        print(f"  解析 {len(chans)} 条，去重后新增 {len(new)} 条")

    if not all_channels:
        print("一条都没抓到，检查网络或种子地址。")
        return 1

    if args.max_lines:
        per_name, kept = {}, []
        for ch in all_channels:
            key = (ch.country_label, ch.name)
            if per_name.get(key, 0) < args.max_lines:
                kept.append(ch)
                per_name[key] = per_name.get(key, 0) + 1
        print(f"按同台最多 {args.max_lines} 条线路截断：{len(all_channels)} -> {len(kept)} 条")
        all_channels = kept

    if args.limit:
        per_country, kept = {}, []
        for ch in all_channels:
            n = per_country.get(ch.country_label, 0)
            if n < args.limit:
                kept.append(ch)
                per_country[ch.country_label] = n + 1
        all_channels = kept
        print(f"按每国上限 {args.limit} 截断后共 {len(all_channels)} 条")

    if not args.no_check:
        print(f"开始验活 {len(all_channels)} 条（并发 {args.workers}，超时 {args.timeout}s）…")
        check_all(all_channels, args.workers, args.timeout, args.insecure,
                  retries=args.retries)

    # 通的按延迟排前，可能地域锁的排后，死链剔除到 dead.m3u
    rank = {"ok": 0, "unchecked": 0, "blocked": 1, "dead": 2}
    alive = sorted([c for c in all_channels if c.status != "dead"],
                   key=lambda c: (rank[c.status], c.latency_ms if c.latency_ms >= 0 else 10**9))
    dead = [c for c in all_channels if c.status == "dead"]

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    by_country = {}
    for ch in alive:
        by_country.setdefault(ch.country_label, []).append(ch)

    for label, chans in sorted(by_country.items(), key=lambda kv: -len(kv[1])):
        name = slug(label, chans[0].country_code)
        write_m3u(out / f"{name}.m3u", chans, group_by_country=False,
                  epg=(name == "cn"))
        write_txt_grouped(out / f"{name}.txt", chans)
    write_m3u(out / "index.country.m3u", alive, epg=True)  # 全球总表，按国家分组
    write_txt(out / "index.txt", by_country)             # TVBox txt 总表
    if dead:
        write_m3u(out / "dead.m3u", dead)

    stats = {}
    for ch in all_channels:
        s = stats.setdefault(ch.country_label,
                             {"total": 0, "ok": 0, "blocked": 0, "dead": 0, "unchecked": 0})
        s["total"] += 1
        s[ch.status] += 1
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seeds": [u for u, _c in seeds],
        "checked": not args.no_check,
        "total": len(all_channels),
        "alive": len(alive),
        "dead": len(dead),
        "by_country": dict(sorted(stats.items(), key=lambda kv: -kv[1]["total"])),
    }
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n完成：共 {len(all_channels)} 条，保留 {len(alive)} 条，"
          f"死链 {len(dead)} 条，覆盖 {len(by_country)} 个国家/地区")
    print(f"输出目录: {out.resolve()}")
    for label, s in list(report["by_country"].items())[:15]:
        print(f"  {label}: 共{s['total']} 通{s['ok']} 地域锁{s['blocked']} 死{s['dead']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
