#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把分文件按系统拼装顺序合并成《收益时刻总结skill_完整版.md》。

修改任一分文件后重新运行本脚本，完整版随之更新：
    python3 scripts/build_full.py
"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "收益时刻总结skill_完整版.md")

# (拼装位置, 文件名, 标题)
ORDER = [
    ("系统提示词", "01_主提示词.md", "收益时刻总结 agent 主提示词（自部署 DeepSeek 版）"),
    ("系统提示词", "08_参数表.md", "规则文件 08：参数表"),
    ("用户消息", "02_规则_数据读取.md", "规则文件 02：数据读取"),
    ("用户消息", "03_规则_成败判定.md", "规则文件 03：成败判定"),
    ("用户消息", "04_规则_超额收益与校验.md", "规则文件 04：超额收益与校验"),
    ("用户消息", "05_规则_归因与案例记忆.md", "规则文件 05：归因与案例记忆"),
    ("用户消息", "06_输出格式与校验.md", "规则文件 06：输出格式与校验"),
    ("用户消息", "07_案例.md", "规则文件 07：案例"),
]


def body(path):
    """去掉文件的第一行标题，返回正文。"""
    lines = open(os.path.join(BASE, path), encoding="utf-8").read().split("\n")
    assert lines[0].startswith("# "), path + " 第一行应为标题"
    return "\n".join(lines[1:]).strip("\n")


def main():
    parts = [
        "# 收益时刻总结 skill（完整版）",
        "",
        "> 本文件把总结 skill 的各部分按系统拼装顺序合并为一个独立文件，内容与 `revmoment-review-skill-deepseek/` 目录中的分文件相同。修改规则时改分文件，再运行 `scripts/build_full.py` 重新生成本文件。",
        "",
        "整理依据：《收益时刻总结规则卡》（2026 年 12 月 17 日定稿，16 张卡片，17 项问答记录）。整理日期：2026 年 12 月 17 日。",
        "",
        "## 拼装顺序",
        "",
        "| 顺序 | 拼装位置 | 内容 | 对应文件 |",
        "|---|---|---|---|",
    ]
    for i, (pos, path, title) in enumerate(ORDER, 1):
        parts.append("| %d | %s | %s | `%s` |" % (i, pos, title, path))
    parts += [
        "",
        "校验程序 `scripts/validate_output.py` 和自测 `tests/test_validate.py` 在目录中单独提供，不拼进提示词。使用说明见目录中的 `README.md`。",
        "",
    ]
    for _, path, _ in ORDER:
        parts += ["---", "", body(path), ""]
    open(OUT, "w", encoding="utf-8").write("\n".join(parts).rstrip("\n") + "\n")
    print("已生成：" + OUT)


if __name__ == "__main__":
    main()
