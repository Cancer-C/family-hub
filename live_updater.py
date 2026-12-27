import concurrent.futures
import datetime
import html
import os
import re
import time
import urllib.parse
import urllib.request

SOURCES_FILE = "live_sources.txt"
OUT_M3U = "live_top5.m3u"
OUT_HTML = "dist_live/index.html"
OUT_DIST_M3U = "dist_live/live_top5.m3u"

TOP_N_PER_CHANNEL = 5       # 每个频道最多保留前 5 快的线路
MAX_TEST_PER_SOURCE = 120   # 每个源最多抽测频道数（优先测央视、卫视）
MAX_WORKERS = 20            # 并发测速线程数
REQ_TIMEOUT = 5
SEG_READ_BYTES = 512 * 1024 # 每个分片最多读取 512KB 计算速度

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def load_sources():
    items = []
    if not os.path.exists(SOURCES_FILE):
        return items
    with open(SOURCES_FILE, "r", encoding="utf-8-sig") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "|" not in s:
                continue
            name, url = s.split("|", 1)
            url = url.strip()
            if url.startswith(("http://", "https://")):
                items.append((name.strip(), url))
    return items


def fetch_text(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def parse_playlist(text, source_name):
    res = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return res
    if any(ln.startswith("#EXTINF") for ln in lines[:30]):
        cur_name, cur_group = "", "其他"
        grp_re = re.compile(r'group-title="([^"]*)"', re.I)
        for ln in lines:
            if ln.startswith("#EXTINF"):
                m = grp_re.search(ln)
                cur_group = m.group(1).strip() if m else "其他"
                cur_name = ln.rsplit(",", 1)[-1].strip()
            elif ln.startswith(("http://", "https://")) and cur_name:
                res.append({"name": cur_name, "group": cur_group, "url": ln, "source": source_name})
                cur_name = ""
    else:
        cur_group = "其他"
        for ln in lines:
            if "#genre#" in ln:
                cur_group = ln.split(",", 1)[0].strip() or "其他"
                continue
            if "," in ln:
                name, urls = ln.split(",", 1)
                for u in urls.split("#"):
                    u = u.strip()
                    if u.startswith(("http://", "https://")):
                        res.append({"name": name.strip(), "group": cur_group, "url": u, "source": source_name})
    return res


def priority_key(item):
    t = f"{item['group']} {item['name']}".upper()
    if "CCTV" in t or "央视" in t:
        return (0, item["name"])
    if "卫视" in t:
        return (1, item["name"])
    if "少儿" in t or "卡通" in t or "动画" in t:
        return (2, item["name"])
    return (3, item["name"])


def probe_speed(item):
    url = item["url"]
    t0 = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=REQ_TIMEOUT) as resp:
            if getattr(resp, "status", 200) not in (200, 206):
                return None
            head = resp.read(65536)
            latency_ms = int((time.monotonic() - t0) * 1000)
            if not head:
                return None
            text = head.decode("utf-8", errors="ignore")
            if text.lstrip().startswith("#EXTM3U"):
                rest = resp.read(256 * 1024).decode("utf-8", errors="ignore")
                segs = [
                    urllib.parse.urljoin(resp.geturl() or url, ln.strip())
                    for ln in (text + rest).splitlines()
                    if ln.strip() and not ln.strip().startswith("#")
                ]
                if not segs:
                    return None
                seg_url = segs[-1]
                s0 = time.monotonic()
                sreq = urllib.request.Request(seg_url, headers={"User-Agent": USER_AGENT})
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
                    kbps = round((total / 1024.0) / elapsed, 1)
            else:
                total = len(head)
                while total < SEG_READ_BYTES and (time.monotonic() - t0) < REQ_TIMEOUT:
                    chunk = resp.read(32768)
                    if not chunk:
                        break
                    total += len(chunk)
                elapsed = max(time.monotonic() - t0, 0.001)
                if total < 2048:
                    return None
                kbps = round((total / 1024.0) / elapsed, 1)
        out = dict(item)
        out["speed_kbps"] = kbps
        out["latency_ms"] = latency_ms
        return out
    except Exception:
        return None


def main():
    sources = load_sources()
    candidates = []
    seen = set()
    for name, url in sources:
        try:
            items = parse_playlist(fetch_text(url), name)
            items.sort(key=priority_key)
            for it in items[:MAX_TEST_PER_SOURCE]:
                k = (it["name"], it["url"])
                if k not in seen:
                    seen.add(k)
                    candidates.append(it)
        except Exception as e:
            print(f"[跳过] {name}: {e}")

    passed = []
    if candidates:
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            for r in ex.map(probe_speed, candidates):
                if r:
                    passed.append(r)

    grouped = {}
    for p in passed:
        grouped.setdefault(p["group"], {}).setdefault(p["name"], []).append(p)

    m3u_lines = ["#EXTM3U"]
    summary_rows = []
    for grp in sorted(grouped.keys()):
        for ch in sorted(grouped[grp].keys()):
            best = sorted(
                grouped[grp][ch],
                key=lambda x: (-x["speed_kbps"], x["latency_ms"]),
            )[:TOP_N_PER_CHANNEL]
            for b in best:
                safe_grp = grp.replace('"', "")
                m3u_lines.append(f'#EXTINF:-1 group-title="{safe_grp}",{ch}')
                m3u_lines.append(b["url"])
            summary_rows.append(
                f"<tr><td>{html.escape(grp)}</td><td>{html.escape(ch)}</td>"
                f"<td>{len(best)}</td><td><b>{best[0]['speed_kbps']} KB/s</b></td>"
                f"<td>{best[0]['latency_ms']} ms</td></tr>"
            )

    if len(summary_rows) >= 3:
        m3u_text = "\n".join(m3u_lines) + "\n"
        with open(OUT_M3U, "w", encoding="utf-8") as f:
            f.write(m3u_text)
        os.makedirs("dist_live", exist_ok=True)
        with open(OUT_DIST_M3U, "w", encoding="utf-8") as f:
            f.write(m3u_text)
        now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M 北京时间")
        with open(OUT_HTML, "w", encoding="utf-8") as f:
            f.write(
                f"<!doctype html><meta charset='utf-8'><title>直播测速 Top5</title>"
                f"<h3>直播自动测速（每 2 小时更新｜{now}）</h3>"
                f"<p>可用频道：{len(summary_rows)}｜每个台最多保留前 {TOP_N_PER_CHANNEL} 快线路</p>"
                f"<table border='1' cellspacing='0' cellpadding='6'>"
                f"<tr><th>分组</th><th>频道</th><th>保留线路</th><th>最快速度</th><th>延迟</th></tr>"
                f"{''.join(summary_rows)}</table>"
            )
    print(f"测速完成：候选 {len(candidates)}，通过 {len(passed)}，输出频道 {len(summary_rows)}")


if __name__ == "__main__":
    main()
