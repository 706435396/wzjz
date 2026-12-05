#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build-icons.py —— 为工具卡片批量生成配图（本地 WebP，零外链依赖）

逻辑：
  1. 扫描所有 public/**/data/list.json，从每个工具的 url 提取外部域名；
  2. 每个域名只下载一次图标（DuckDuckGo 图标源，可访问性好），Pillow 统一转 128x128 WebP；
  3. 下载失败/无图标的域名，用域名首字母 + 分类色生成占位图，保证每个工具都有图；
  4. 输出 public/icons/<domain>.webp 与映射表 scripts/.icon-map.json；
  5. 幂等：已存在的图标文件不重复下载；--force 强制重下。

用法：
  python scripts/build-icons.py            # 全量生成
  python scripts/build-icons.py --limit 20 # 只处理前 20 个域名（测试用）
  python scripts/build-icons.py --force    # 强制重下所有图标
"""
import os
import re
import io
import json
import sys
import time
import hashlib
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("需要 Pillow：pip install pillow")
    sys.exit(1)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC = os.path.join(ROOT, "public")
ICON_DIR = os.path.join(PUBLIC, "icons")
MAP_FILE = os.path.join(ROOT, "scripts", ".icon-map.json")

ICON_SIZE = 128          # 从图标源取回后归一化的正方形尺寸
BANNER_W, BANNER_H = 600, 140  # 输出横幅尺寸，匹配 .card-img 的 100% x 140px / object-fit:cover
HTTP_TIMEOUT = 12
MAX_WORKERS = 16

# 图标源：DuckDuckGo 稳定可用，国内可访问；Google favicon 国内 301 不可用
ICON_SOURCES = [
    "https://icons.duckduckgo.com/ip3/{host}.ico",
]

# 分类配色（用于占位图背景，按域名 hash 取色）
PLACEHOLDER_COLORS = [
    (72, 101, 178), (46, 139, 112), (150, 88, 175), (194, 106, 52),
    (52, 130, 168), (176, 74, 96), (98, 138, 62), (128, 98, 176),
]


def collect_hosts():
    """扫描工具数据，返回 {host: set(category)} 与 工具总数。"""
    host_cats = {}
    total = 0
    for dirpath, _, files in os.walk(PUBLIC):
        if "list.json" not in files:
            continue
        if os.path.basename(dirpath) != "data":
            continue
        path = os.path.join(dirpath, "list.json")
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        for tool in data.get("tools", []):
            total += 1
            u = str(tool.get("url", ""))
            m = re.match(r"https?://([^/]+)", u)
            if not m:
                continue
            host = m.group(1).lower().split(":")[0]
            # 本站自己的子域不下载图标（用站点统一占位图）
            if host.endswith("72tool.com"):
                continue
            host = host[4:] if host.startswith("www.") else host
            host_cats.setdefault(host, set()).add(str(tool.get("category", "")))
    return host_cats, total


def pick_bg(host):
    """按域名 hash 选一个稳定的柔和背景色（横幅底色）。"""
    h = int(hashlib.md5(host.encode()).hexdigest(), 16)
    r, g, b = PLACEHOLDER_COLORS[h % len(PLACEHOLDER_COLORS)]
    # 调亮、降低饱和度，避免卡片太花
    return tuple(int(c * 0.55 + 255 * 0.45) for c in (r, g, b))


def to_banner(im, host):
    """把正方形 logo 居中贴到柔和色横幅上，匹配卡片 600x140 展示。"""
    bg = Image.new("RGB", (BANNER_W, BANNER_H), pick_bg(host))
    logo = im.convert("RGBA")
    maxh = int(BANNER_H * 0.78)
    # 源图很小（如 16px 的老站 favicon）时最多放大 3 倍，避免糊成马赛克；
    # 小 logo 居中留白反而更精致。大图正常放大到横幅高度 78%。
    src_max = max(logo.size)
    if src_max < 48:
        upscale = min(maxh / src_max, 3.0)
        new_size = max(1, int(src_max * upscale))
        logo = logo.resize((new_size, new_size), Image.LANCZOS)
    logo.thumbnail((maxh, maxh), Image.LANCZOS)
    x = (BANNER_W - logo.width) // 2
    y = (BANNER_H - logo.height) // 2
    bg.paste(logo, (x, y), logo)
    return bg


def fallback_icon(host, category=""):
    """生成域名首字母占位横幅（分类色背景 + 白色首字母）。"""
    bg = pick_bg(host)
    im = Image.new("RGB", (BANNER_W, BANNER_H), bg)
    d = ImageDraw.Draw(im)
    letter = host[0].upper() if host else "?"
    font = None
    for fp in ["C:/Windows/Fonts/segoeuib.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
        if os.path.exists(fp):
            try:
                font = ImageFont.truetype(fp, 92)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()
    box = d.textbbox((0, 0), letter, font=font)
    w, ht = box[2] - box[0], box[3] - box[1]
    d.text(((BANNER_W - w) / 2, (BANNER_H - ht) / 2 - 8), letter, fill="white", font=font)
    return im


def fetch_icon(host):
    """下载并转成 128x128 RGBA 图；失败返回 None。"""
    last = None
    for tpl in ICON_SOURCES:
        url = tpl.format(host=host)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; toolnav-icons/1.0)"})
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
                raw = r.read()
            if len(raw) < 100:
                continue
            im = Image.open(io.BytesIO(raw))
            n = getattr(im, "n_frames", 1)
            if n > 1:
                # ICO 常含多尺寸帧，必须取面积最大的一帧；最后一帧往往只有 16px。
                best, best_area = 0, 0
                for idx in range(n):
                    im.seek(idx)
                    area = im.width * im.height
                    if area > best_area:
                        best, best_area = idx, area
                im.seek(best)
            im = im.convert("RGBA")
            # 居中缩放到 128x128，透明背景
            im.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
            canvas = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
            canvas.paste(im, ((ICON_SIZE - im.width) // 2, (ICON_SIZE - im.height) // 2))
            return canvas
        except Exception as e:
            last = e
            continue
    return None


def process_host(host, force=False):
    """处理单个域名，返回 (host, source) source ∈ ddg/fallback/cached。"""
    safe = re.sub(r"[^a-z0-9._-]", "_", host)
    out = os.path.join(ICON_DIR, safe + ".webp")
    if os.path.exists(out) and not force:
        return host, "cached"
    im = fetch_icon(host)
    if im is None:
        im = fallback_icon(host)
        source = "fallback"
    else:
        im = to_banner(im, host)
        source = "ddg"
    im.save(out, "WEBP", quality=86, method=6)
    return host, source


def main():
    force = "--force" in sys.argv
    limit = None
    if "--limit" in sys.argv:
        try:
            limit = int(sys.argv[sys.argv.index("--limit") + 1])
        except Exception:
            pass

    host_cats, total = collect_hosts()
    hosts = sorted(host_cats)
    if limit:
        hosts = hosts[:limit]
    os.makedirs(ICON_DIR, exist_ok=True)

    print(f"工具 {total} 个 | 独立外部域名 {len(host_cats)} 个 | 本次处理 {len(hosts)} 个")
    stats = {"ddg": 0, "fallback": 0, "cached": 0}
    t0 = time.time()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futs = {ex.submit(process_host, h, force): h for h in hosts}
        done = 0
        for fut in as_completed(futs):
            host, source = fut.result()
            stats[source] += 1
            done += 1
            if done % 50 == 0 or done == len(hosts):
                print(f"  进度 {done}/{len(hosts)} | 图标源 {stats['ddg']} 占位 {stats['fallback']} 缓存 {stats['cached']} | {time.time()-t0:.0f}s")

    # 写映射表（供写入脚本使用）
    mapping = OrderedDict()
    for h in sorted(host_cats):
        safe = re.sub(r"[^a-z0-9._-]", "_", h)
        mapping[h] = f"/icons/{safe}.webp"
    with open(MAP_FILE, "w", encoding="utf-8") as f:
        json.dump(mapping, f, ensure_ascii=False, indent=2)

    print(f"完成：{stats} | 耗时 {time.time()-t0:.0f}s")
    print(f"图标目录：{ICON_DIR}")
    print(f"映射表：{MAP_FILE}（{len(mapping)} 条）")


if __name__ == "__main__":
    main()
