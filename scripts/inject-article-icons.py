#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
inject-article-icons.py —— 给文章写入分类主题配图（img / alt）
依赖 scripts/.article-icon-map.json（分类 -> 图标路径），由分类主题图生成步骤产出。
幂等：值无变化不写盘。
"""
import os
import json
import glob

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAP_FILE = os.path.join(ROOT, "scripts", ".article-icon-map.json")


def main():
    with open(MAP_FILE, encoding="utf-8") as f:
        cmap = json.load(f)
    total = matched = changed = changed_files = 0
    for path in glob.glob(os.path.join(ROOT, "public", "**", "article", "list.json"), recursive=True):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        arts = data.get("articles", [])
        if not arts:
            continue
        fc = False
        for a in arts:
            total += 1
            cat = str(a.get("category", "")).strip()
            img = cmap.get(cat) or cmap.get("Guide")
            if not img:
                continue
            matched += 1
            alt = (str(a.get("title", "文章")) + " - " + (cat or "教程"))[:100]
            if a.get("img") != img or a.get("alt") != alt:
                a["img"] = img
                a["alt"] = alt
                changed += 1
                fc = True
        if fc:
            changed_files += 1
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
    print(f"文章 {total} | 匹配 {matched} | 改动 {changed} 条 | 改动文件 {changed_files} 个")


if __name__ == "__main__":
    main()
