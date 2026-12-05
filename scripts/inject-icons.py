#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
inject-icons.py —— 把生成的图标路径写入工具数据（img / alt 字段）

逻辑：
  1. 读 scripts/.icon-map.json（域名 -> /icons/xxx.webp 映射）；
  2. 遍历所有 public/**/data/list.json，按工具 url 的域名匹配图标；
  3. 写入 img（图标路径）与 alt（SEO 友好替代文本）字段；
  4. 幂等：字段值无变化则不写盘，不制造假 diff；
  5. --dry-run 只统计不写盘。

用法：
  python scripts/inject-icons.py --dry-run   # 预览影响范围
  python scripts/inject-icons.py             # 实际写入
"""
import os
import re
import json
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC = os.path.join(ROOT, "public")
MAP_FILE = os.path.join(ROOT, "scripts", ".icon-map.json")


def load_map():
    with open(MAP_FILE, encoding="utf-8") as f:
        return json.load(f)


def host_of(url):
    m = re.match(r"https?://([^/]+)", str(url))
    if not m:
        return ""
    h = m.group(1).lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def alt_text(tool):
    """SEO 友好的 alt：工具名 + 用途，控制在合理长度。"""
    name = str(tool.get("originName") or tool.get("name") or "").strip()
    cat = str(tool.get("category") or "").strip()
    desc = str(tool.get("desc") or "").strip()
    if not name:
        name = "工具"
    parts = [name]
    if cat:
        parts.append(cat)
    alt = " - ".join(parts)
    return alt[:100]


def main():
    dry = "--dry-run" in sys.argv
    mapping = load_map()
    total_tools = matched = changed_files = changed_tools = missing = 0

    for dirpath, _, files in os.walk(PUBLIC):
        if "list.json" not in files or os.path.basename(dirpath) != "data":
            continue
        path = os.path.join(dirpath, "list.json")
        try:
            with open(path, encoding="utf-8") as f:
                raw = f.read()
            data = json.loads(raw)
        except Exception:
            continue
        tools = data.get("tools", [])
        if not tools:
            continue
        file_changed = False
        for t in tools:
            total_tools += 1
            host = host_of(t.get("url", ""))
            if host.endswith("72tool.com") or host == "72tool.com":
                # 本站自链工具：用站点统一占位图（首页 logo 横幅）
                img = "/icons/72tool.com.webp"
            else:
                img = mapping.get(host)
            if not img:
                missing += 1
                continue
            matched += 1
            alt = alt_text(t)
            if t.get("img") != img or t.get("alt") != alt:
                t["img"] = img
                t["alt"] = alt
                changed_tools += 1
                file_changed = True
        if file_changed:
            changed_files += 1
            if not dry:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                    f.write("\n")

    print(f"{'[DRY-RUN] ' if dry else ''}工具总数 {total_tools} | 匹配图标 {matched} | 无匹配 {missing}")
    print(f"{'[DRY-RUN] ' if dry else ''}改动工具 {changed_tools} 条 | 改动文件 {changed_files} 个")


if __name__ == "__main__":
    main()
