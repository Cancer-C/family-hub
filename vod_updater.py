import concurrent.futures
import datetime
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

SOURCES_FILE = "vod_sources.txt"
OUT_TV_JSON = "vod.json"
LIVE_TOP5_URL = "https://raw.githubusercontent.com/Cancer-C/family-hub/main/live_top5.m3u"

MAX_WORKERS = 12
REQ_TIMEOUT = 8
SEG_READ_BYTES = 256 * 1024
MAX_CANDIDATES = 80
MAX_SITES_KEEP = 25
MAX_VIDEO_TRIES = 3

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

BLACKLIST_KEYWORDS = [
    "18+", "18.json", "/18/", "成人", "伦理", "里番", "福利片", "午夜",
    "三级", "无码", "有码", "情色", "色情", "麻豆", "porn", "xxx",
    "jable", "moduapi", "moduzy", "hongniuzy", "fhapi9", "shayuapi",
    "264788.xyz", "支持作者", "加群", "公众号", "盗版",
]

ADULT_CLASS_KEYWORDS = [
    "伦理", "里番", "成人", "福利", "三级", "无码", "有码",
    "偷拍", "情色", "色情", "女优", "av", "madou", "麻豆", "擦边", "18+",
]


def normalize_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    try:
        parts = urllib.parse.urlsplit(u)
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
            return u
        host = (parts.hostname or "").encode("idna").decode("ascii")
        netloc = f"{host}:{parts.port}" if parts.port else host
        path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
        query = urllib.parse.quote(parts.query, safe="=&%/?:@!$'()*+,;-._~")
        return urllib.parse.urlunsplit((parts.scheme.lower(), netloc, path, query, ""))
    except Exception:
        return u


def is_blacklisted(text: str) -> bool:
    s = urllib.parse.unquote(str(text or "")).lower()
    return any(k.lower() in s for k in BLACKLIST_KEYWORDS)


def has_adult_class(data: dict) -> bool:
    for c in (data.get("class") or []):
        if not isinstance(c, dict):
            continue
        tname = str(c.get("type_name") or "").lower()
        for kw in ADULT_CLASS_KEYWORDS:
            if kw == "av":
                if re.search(r"(^|[^a-z])av([^a-z]|$)", tname):
                    return True
            elif kw in tname:
                return True
    return False


def root_domain(url: str) -> str:
    host = (urllib.parse.urlsplit(normalize_url(url)).hostname or "").lower().removeprefix("www.")
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def clean_name(raw: str) -> str:
    s = re.sub(r"^\s*(?:\[[^\]]*\]|【[^】]*】)\s*", "", raw or "").strip()
    s = re.sub(r"[|┃｜]+", "", s)
    return s.strip(" -—·") or "未命名站"


def fetch_text(url: str, timeout=REQ_TIMEOUT) -> str:
    req = urllib.request.Request(normalize_url(url), headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def try_json(text: str):
    t = (text or "").lstrip()
    if not t or t[0] not in "{[":
        return None
    try:
        return json.loads(t, strict=False)
    except Exception:
        cleaned = re.sub(r"//.*", "", t)
        cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
        try:
            return json.loads(cleaned, strict=False)
        except Exception:
            return None


def load_sources():
    pinned, candidates = [], []
    if not os.path.exists(SOURCES_FILE):
        return pinned, candidates
    with open(SOURCES_FILE, "r", encoding="utf-8-sig") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "|" not in s:
                continue
            raw_name, url = s.split("|", 1)
            url = url.strip()
            if not url.startswith(("http://", "https://")):
                continue
            is_pin = raw_name.strip().startswith(("[置顶]", "【置顶】"))
            name = clean_name(raw_name)
            norm = normalize_url(url)
            if is_pin:
                pinned.append({"name": name, "url": norm})
            else:
                candidates.append({"name": name, "url": norm})
    return pinned, candidates


def expand_candidates(entries):
    out, seen = [], set()
    for e in entries:
        url = e["url"]
        if "/provide/vod" in url.lower():
            if url not in seen and not is_blacklisted(url):
                seen.add(url)
                out.append(e)
            continue
        try:
            data = try_json(fetch_text(url, timeout=10))
            if not isinstance(data, dict):
                continue
            if "sites" in data:
                for site in (data.get("sites") or []):
                    if not isinstance(site, dict):
                        continue
                    if site.get("type") not in (0, 1, "0", "1") or site.get("jar"):
                        continue
                    api = normalize_url(str(site.get("api") or ""))
                    if not api.startswith(("http://", "https://")) or api in seen:
                        continue
                    sname = clean_name(str(site.get("name") or ""))
                    if is_blacklisted(sname) or is_blacklisted(api):
                        continue
                    seen.add(api)
                    out.append({"name": sname, "url": api})
        except Exception:
            continue
    return out[:MAX_CANDIDATES]


def extract_m3u8(play_url: str):
    urls = []
    for grp in (play_url or "").split("$$$"):
        for ep in grp.split("#"):
            cand = ep.split("$")[-1].strip()
            if cand.startswith(("http://", "https://")) and ".m3u8" in cand.lower():
                urls.append(cand)
                if len(urls) >= 2:
                    return urls
    return urls


def probe_m3u8_speed(url: str):
    t0 = time.monotonic()
    try:
        req = urllib.request.Request(normalize_url(url), headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=REQ_TIMEOUT) as resp:
            body = resp.read(256 * 1024).decode("utf-8", errors="ignore")
            if "#EXTM3U" not in body:
                return None
            segs = [
                urllib.parse.urljoin(resp.geturl() or url, ln.strip())
                for ln in body.splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
            if not segs:
                return None
            s0 = time.monotonic()
            sreq = urllib.request.Request(segs[0], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(sreq, timeout=REQ_TIMEOUT) as sresp:
                total = 0
                while total < SEG_READ_BYTES and (time.monotonic() - s0) < REQ_TIMEOUT:
                    chunk = sresp.read(32768)
                    if not chunk:
                        break
                    total += len(chunk)
                elapsed = max(time.monotonic() - s0, 0.001)
                if total < 2048:
                    return None
                return round((total / 1024.0) / elapsed, 1)
    except Exception:
        return None


def test_site(entry):
    api = entry["url"]
    sep = "&" if "?" in api else "?"
    try:
        text = fetch_text(f"{api}{sep}ac=detail&pg=1", timeout=REQ_TIMEOUT)
        data = try_json(text)
        if not isinstance(data, dict) or has_adult_class(data):
            return None
        items = data.get("list") or []
        if not items:
            return None
        tried = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            if any(k in str(it.get("type_name") or "").lower() for k in ("伦理", "成人", "福利", "三级", "里番")):
                return None
            m3u8s = extract_m3u8(it.get("vod_play_url") or "")
            if not m3u8s:
                continue
            tried += 1
            for u in m3u8s:
                spd = probe_m3u8_speed(u)
                if spd:
                    return {"name": entry["name"], "api": api, "speed": spd, "domain": root_domain(api), "tier": "ok"}
            if tried >= MAX_VIDEO_TRIES:
                break
        if tried > 0:
            return {"name": entry["name"], "api": api, "speed": 0.0, "domain": root_domain(api), "tier": "backup"}
    except Exception:
        return None
    return None


def main():
    pinned, raw_cands = load_sources()
    cands = expand_candidates(raw_cands)

    results = []
    if cands:
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            for r in ex.map(test_site, cands):
                if r:
                    results.append(r)

    results.sort(key=lambda x: (0 if x["tier"] == "ok" else 1, -x["speed"]))
    kept_domains = set()
    final_sites = []

    for i, p in enumerate(pinned, 1):
        final_sites.append({
            "key": f"pin_{i}",
            "name": p["name"],
            "type": 1,
            "api": p["url"],
            "searchable": 1,
            "quickSearch": 1,
            "filterable": 1,
        })
        kept_domains.add(root_domain(p["url"]))

    for r in results:
        if len(final_sites) >= len(pinned) + MAX_SITES_KEEP:
            break
        if r["domain"] in kept_domains:
            continue
        kept_domains.add(r["domain"])
        label = r["name"] if r["tier"] == "ok" else f"{r['name']}（备）"
        final_sites.append({
            "key": f"vod_{len(final_sites) + 1}",
            "name": label,
            "type": 1,
            "api": r["api"],
            "searchable": 1,
            "quickSearch": 1,
            "filterable": 1,
        })

    out = {
        "spider": "",
        "lives": [
            {
                "name": "家庭直播（Top5优选）",
                "type": 0,
                "url": LIVE_TOP5_URL,
                "playerType": 1,
                "epg": "http://epg.51zmt.top:8000/api/diyp/?ch={name}&date={date}",
            }
        ],
        "sites": final_sites,
    }

    with open(OUT_TV_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")

    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    print(f"[{now}] 点播更新完成：置顶 {len(pinned)} 个，自动精选 {len(final_sites) - len(pinned)} 个，写入 {OUT_TV_JSON}")


if __name__ == "__main__":
    main()
