# -*- coding: utf-8 -*-
"""直接导入已有卷（扫描重排稿）到错题本的通用脚本。

与 insert_error_items.py（AI 双解法三段式）不同：本脚本用于导入「原卷自带
答案/解析」的卷子——原卷解析入 userNotes，analysis 留空串，不要求解法分节。

用法:
    python .claude/skills/batch-import-scanned-paper/import_items.py \
        --source "2026.10.07数学复习卷59" \
        --tag "8年级上学期10月复习" \
        --items items.json

items.json 格式: [{"questionText": "...", "answerText": "...", "userNotes": "..."}, ...]
（answerText/userNotes 允许空值或缺失，脚本一律落为空串，绝不写 NULL）

约定:
- 文本字段 NULL 必落空串（详情页 MarkdownRenderer 曾因 NULL 崩溃，f4b3d09 已加兜底但新数据仍应守规）
- masteryLevel 落整数 0（NOT NULL 约束）
- createdAt/updatedAt 写 epoch 毫秒整数，写后回读验证
- 标签不存在则自动创建（isSystem=0, subject='math'）
- 幂等: 同 source + questionText 前 30 字符已存在则跳过
- 首次运行前自动备份 prisma/dev.db.bak-<source>
"""
import argparse
import io
import json
import os
import random
import re
import shutil
import sqlite3
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
DB = os.path.join(ROOT, "prisma", "dev.db")
USER_ID = "cmsaitjp40000yj90s7x0arg4"
MATH_SUBJECT_ID = "cmsaj7ttp0003xnl83dubsa0l"


def cuid(now_ms, seed):
    random.seed(f"{now_ms}-{seed}")
    return "c" + format(now_ms, "x") + "".join(
        random.choice("0123456789abcdefghijklmnopqrstuvwxyz") for _ in range(12)
    )


def main():
    ap = argparse.ArgumentParser(description="原卷直录批量导入")
    ap.add_argument("--source", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--items", required=True, help="items.json 路径")
    ap.add_argument("--grade-semester", default="八年级上")
    args = ap.parse_args()

    items = json.load(open(args.items, encoding="utf-8"))
    assert isinstance(items, list) and items, "items.json 须为非空数组"

    # 0. 格式自检：选项/小问断行提示、$$ 独占行提示
    for i, it in enumerate(items):
        qt = it.get("questionText", "")
        if re.search(r"[^\n(（][（(]\d[）)]", qt):
            print(f"提示第{i+1}条: 题干存在未换行的 (n) 小问/选项编号，请确认断行")
        for field in ("questionText", "answerText", "userNotes"):
            val = it.get(field) or ""
            for j, line in enumerate(val.splitlines()):
                s = line.strip()
                if s.startswith("$$") and len(s) > 2:
                    print(f"提示第{i+1}条 {field}:{j+1}: $$ 未独占行")

    # 1. 备份
    backup = os.path.join(ROOT, "prisma", f"dev.db.bak-{args.source}")
    if not os.path.exists(backup):
        shutil.copy2(DB, backup)
        print("已备份 ->", backup)
    else:
        print("备份已存在:", backup)

    db = sqlite3.connect(DB)
    c = db.cursor()
    now = int(time.time() * 1000)

    # 2. 标签
    tag = c.execute(
        "SELECT id FROM KnowledgeTag WHERE name=? AND userId IS NOT NULL", (args.tag,)
    ).fetchone()
    if tag:
        tag_id = tag[0]
        print("标签已存在:", tag_id)
    else:
        tag_id = cuid(now, "tag")
        c.execute(
            "INSERT INTO KnowledgeTag (id, name, subject, parentId, `order`, code,"
            " isSystem, userId, createdAt, updatedAt) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (tag_id, args.tag, "math", None, 0, None, 0, USER_ID, now, now),
        )
        print("已创建标签:", tag_id)

    # 3. 逐条插入（文本字段一律空串，不写 NULL）
    inserted = []
    for i, it in enumerate(items):
        qt = it.get("questionText", "") or ""
        ans = it.get("answerText", "") or ""
        notes = it.get("userNotes", "") or ""
        assert qt.strip(), f"第{i+1}条题干为空"
        dup = c.execute(
            "SELECT id FROM ErrorItem WHERE source=? AND questionText LIKE ?",
            (args.source, qt[:30] + "%"),
        ).fetchone()
        if dup:
            print(f"第{i+1}条: 已存在 {dup[0]}，跳过")
            continue
        item_id = cuid(now, f"{i}-{args.source}")
        c.execute(
            "INSERT INTO ErrorItem (id, userId, subjectId, originalImageUrl, ocrText,"
            " questionText, answerText, analysis, wrongAnswerText, mistakeAnalysis,"
            " mistakeStatus, knowledgePoints, geogebraCommands, source, errorType,"
            " userNotes, masteryLevel, gradeSemester, paperLevel, createdAt, updatedAt)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                item_id, USER_ID, MATH_SUBJECT_ID, it.get("originalImageUrl", "") or "",
                None, qt, ans, "", None, None,
                "not_attempted", None, None, args.source, None,
                notes, 0, args.grade_semester, "a", now, now,
            ),
        )
        c.execute(
            "INSERT INTO _ErrorItemToKnowledgeTag (A, B) VALUES (?,?)", (item_id, tag_id)
        )
        inserted.append((i + 1, item_id))
        print(f"第{i+1}条: 已插入 {item_id}")

    db.commit()

    # 4. 验证
    total = c.execute("SELECT count(*) FROM ErrorItem WHERE source=?", (args.source,)).fetchone()[0]
    nulls = c.execute(
        "SELECT count(*) FROM ErrorItem WHERE source=? AND"
        " (questionText IS NULL OR answerText IS NULL OR analysis IS NULL OR userNotes IS NULL)",
        (args.source,),
    ).fetchone()[0]
    bad_dates = c.execute(
        "SELECT count(*) FROM ErrorItem WHERE source=? AND"
        " (typeof(createdAt)!='integer' OR typeof(updatedAt)!='integer')",
        (args.source,),
    ).fetchone()[0]
    tagged = c.execute(
        "SELECT count(*) FROM ErrorItem e JOIN _ErrorItemToKnowledgeTag t ON t.A=e.id"
        " WHERE e.source=? AND t.B=?", (args.source, tag_id),
    ).fetchone()[0]
    print(f"完成：插入 {len(inserted)} 条")
    print(f"验证: source 总数 {total} | NULL 文本字段 {nulls} | 非整数日期 {bad_dates} | 带标签 {tagged}")
    assert nulls == 0, "存在 NULL 文本字段！"
    assert bad_dates == 0, "存在非整数日期记录！"
    db.close()


if __name__ == "__main__":
    main()
