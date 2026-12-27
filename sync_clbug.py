import os
import re
import urllib.parse
import urllib.request

CLBUG_URL = "https://tvbox.clbug.com/user.php"
SOURCES_FILE = "vod_sources.txt"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# 左侧是 vod_sources.txt 里的名称，右侧是在导航页里匹配用的关键词
NAME_KEYWORDS = {
    "影视仓": ["影视仓"],
    "王小二": ["王小二", "王二小"],
    "二月红": ["二月红"],
    "饭太硬": ["饭太硬"],
    "饭太硬备用": ["饭太硬备用", "饭太硬备"],
    "肥猫": ["肥猫"],
    "欧歌单仓": ["欧歌"],
    "天微单仓": ["天微"],
}


def fetch_html(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def extract_pairs(html: str):
    """尽量兼容导航页常见排版：提取 (名称/上下文, url)"""
    pairs = []
    # 1. 匹配 <a href="http...">名称</a>
    for m in re.finditer(r'<a[^>]+href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
        url = m.group(1).strip()
        text = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if text:
            pairs.append((text, url))

    # 2. 匹配同一行/附近出现的 "名称 ... http://..." 或文本块
    plain = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", html, flags=re.I)
    plain = re.sub(r"<[^>]+>", " ", plain)
    for line in plain.splitlines():
        line = " ".join(line.split())
        urls = re.findall(r"https?://[^\s\"'<>，。；、]+", line)
        for u in urls:
            u = u.rstrip(".,;:)")
            pairs.append((line, u))
    return pairs


def find_latest_url(name: str, pairs):
    keywords = NAME_KEYWORDS.get(name, [name])
    for kw in keywords:
        for text, url in pairs:
            if kw in text:
                # 排除导航页自身的链接
                if "clbug.com" in url.lower():
                    continue
                return url
    return None


def main():
    if not os.path.exists(SOURCES_FILE):
        print(f"未找到 {SOURCES_FILE}，跳过巡检。")
        return

    try:
        html = fetch_html(CLBUG_URL)
    except Exception as e:
        print(f"抓取 {CLBUG_URL} 失败，保留现有 {SOURCES_FILE}：{e}")
        return

    pairs = extract_pairs(html)
    if not pairs:
        print("导航页未解析到有效链接，保留现有配置。")
        return

    with open(SOURCES_FILE, "r", encoding="utf-8-sig") as f:
        lines = f.readlines()

    new_lines = []
    changed = 0
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#") or "|" not in s:
            new_lines.append(line)
            continue

        raw_name, old_url = s.split("|", 1)
        old_url = old_url.strip()
        clean_name = re.sub(r"^\s*(?:\[[^\]]*\]|【[^】]*】)\s*", "", raw_name).strip()

        new_url = find_latest_url(clean_name, pairs)
        if new_url and new_url != old_url:
            print(f"[更新] {clean_name}: {old_url} -> {new_url}")
            new_lines.append(f"{raw_name.strip()}|{new_url}\n")
            changed += 1
        else:
            new_lines.append(line)

    if changed > 0:
        with open(SOURCES_FILE, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
        print(f"巡检完成：已自动更新 {changed} 个源地址到 {SOURCES_FILE}")
    else:
        print("巡检完成：所有源地址均为最新，无需修改。")


if __name__ == "__main__":
    main()
