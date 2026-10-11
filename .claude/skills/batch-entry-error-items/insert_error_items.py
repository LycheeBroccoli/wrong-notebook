# -*- coding: utf-8 -*-
"""错题批量录入通用脚本（batch-entry-error-items skill 的入库入口）。

用法:
    python .claude/skills/batch-entry-error-items/insert_error_items.py \
        --source "2026.10.20数学复习卷156" \
        --tag "8年级上学期10月复习" \
        --items-dir tmp/review156/items \
        q1 q2 q3 ...
    # 可选: --image q24=path/to/image54.png q42=path/to/image88.png
    #       --backup-suffix review156   (备份名 prisma/dev.db.bak-<suffix>，默认取 source)

约定:
- 每题一个 md 文件 <qid>.md（qid 形如 q1、q24），三段式结构:
      <!-- questionText --> / <!-- answerText --> / <!-- analysis -->
- analysis 内须含 "# 解法一【...】" 与 "# 解法二【...】" 分节标题（或多解法 # 解法N【...】）。
- 幂等: 同 source + 题干前 30 字符已存在则跳过。改过题干后勿重跑插入，应直接 UPDATE。
- createdAt/updatedAt 写 epoch 毫秒整数（Prisma P2023 教训），写后回读验证。
- 标签不存在则自动创建（isSystem=0, subject='math'）。
- 首次运行前自动备份 prisma/dev.db。
"""
import argparse
import base64
import io
import os
import random
import re
import shutil
import sqlite3
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = os.path.abspath(os.path.dirname(__file__))
# .claude/skills/batch-entry-error-items/ -> 仓库根（三层 ..）
ROOT = os.path.abspath(os.path.join(ROOT, "..", "..", ".."))
DB = os.path.join(ROOT, "prisma", "dev.db")
USER_ID = "cmsaitjp40000yj90s7x0arg4"
MATH_SUBJECT_ID = "cmsaj7ttp0003xnl83dubsa0l"  # Subject 表"数学"

SEG_RE = re.compile(
    r"<!--\s*questionText\s*-->\n(.*?)\n<!--\s*answerText\s*-->\n(.*?)\n<!--\s*analysis\s*-->\n(.*)",
    re.S,
)
SOLUTION_RE = re.compile(r"^# 解法[一二三四五六七八九十\d]+【.+】\s*$", re.M)


def parse_md(path):
    text = open(path, encoding="utf-8").read()
    assert "\t" not in text, f"{path}: 含 TAB"
    m = SEG_RE.match(text)
    assert m, f"{path}: 缺少 questionText/answerText/analysis 分段标记"
    q, a, body = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
    assert "# 解法一【" in body, f"{path}: 缺解法一"
    solutions = SOLUTION_RE.findall(body)
    assert len(solutions) >= 2, f"{path}: 解法分节不足 2 个: {solutions}"
    # 块级 $$ 必须独占一行
    for i, line in enumerate(body.splitlines()):
        s = line.strip()
        if s.startswith("$$") and len(s) > 2:
            raise AssertionError(f"{path}:{i+1}: $$ 未独占一行: {s[:60]}")
    # $ 内禁嵌 \( \)（KaTeX "Can't use '\(' in math mode"）
    for field_name, val in (("questionText", q), ("answerText", a), ("analysis", body)):
        for i, line in enumerate(val.splitlines()):
            inline = re.findall(r"\$[^$\n]+\$", line)
            for frag in inline:
                assert "\\(" not in frag and "\\)" not in frag, (
                    f"{path}:{i+1}: {field_name} 行内公式内嵌 \\( \\): {frag[:60]}"
                )
    return q, a, body


def data_uri(path):
    with open(path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode()


def cuid(now_ms, seed):
    random.seed(f"{now_ms}-{seed}")
    return "c" + format(now_ms, "x") + "".join(
        random.choice("0123456789abcdefghijklmnopqrstuvwxyz") for _ in range(12)
    )


def main():
    ap = argparse.ArgumentParser(description="错题批量录入")
    ap.add_argument("--source", required=True, help="source 字段值，如 2026.10.20数学复习卷156")
    ap.add_argument("--tag", required=True, help="标签名，不存在则创建")
    ap.add_argument("--items-dir", required=True, help="题目 md 目录，如 tmp/review156/items")
    ap.add_argument("--image", action="append", default=[],
                    metavar="QID=PATH", help="题目图片，如 q24=tmp/r156/media/image54.png，可多次")
    ap.add_argument("--backup-suffix", default=None, help="备份名后缀，默认用 source")
    ap.add_argument("qids", nargs="+", help="题号列表，如 q1 q2 q3（对应 items-dir 下 q1.md ...）")
    args = ap.parse_args()

    items_dir = args.items_dir if os.path.isabs(args.items_dir) else os.path.join(ROOT, args.items_dir)
    images = {}
    for spec in args.image:
        qid, path = spec.split("=", 1)
        path = path if os.path.isabs(path) else os.path.join(ROOT, path)
        images[qid] = path

    # 0. 题干编号小问断行规范自检（提醒，不阻断）: (1) 前无换行可能是漏断行
    for qid in args.qids:
        path = os.path.join(items_dir, f"{qid}.md")
        m = SEG_RE.match(open(path, encoding="utf-8").read())
        for field_name, val in (("questionText", m.group(1)), ("answerText", m.group(2))):
            if re.search(r"[^\n(（][（(]\d[）)]", val):
                print(f"提示 {qid}: {field_name} 存在未换行的 (n) 小问编号，请确认排版是否需要断行")

    # 1. 备份
    suffix = args.backup_suffix or args.source
    backup = os.path.join(ROOT, "prisma", f"dev.db.bak-{suffix}")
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

    # 3. 逐题插入
    inserted = []
    for qid in args.qids:
        path = os.path.join(items_dir, f"{qid}.md")
        q, a, body = parse_md(path)
        # 幂等查重（两道防线）:
        # 1) 题号标号: **第N题** 前缀（题干改版后仍然唯一）
        # 2) 题干前 30 字符（旧数据无标号时兜底）
        qnum = qid.lstrip("q")
        dup = c.execute(
            "SELECT id FROM ErrorItem WHERE source=? AND questionText LIKE ?",
            (args.source, f"%**第{int(qnum)}题**%"),
        ).fetchone() or c.execute(
            "SELECT id FROM ErrorItem WHERE source=? AND questionText LIKE ?",
            (args.source, q[:30] + "%"),
        ).fetchone()
        if dup:
            print(f"{qid}: 已存在 {dup[0]}，跳过")
            continue
        item_id = cuid(now, f"{qid}-{args.source}")
        img = data_uri(images[qid]) if qid in images else ""
        c.execute(
            "INSERT INTO ErrorItem (id, userId, subjectId, originalImageUrl, ocrText,"
            " questionText, answerText, analysis, wrongAnswerText, mistakeAnalysis,"
            " mistakeStatus, knowledgePoints, geogebraCommands, source, errorType,"
            " userNotes, masteryLevel, gradeSemester, paperLevel, createdAt, updatedAt)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                item_id, USER_ID, MATH_SUBJECT_ID, img, None, q, a, body, None, None,
                "not_attempted", None, None, args.source, None, None,
                0, "八年级上", "a", now, now,
            ),
        )
        c.execute(
            "INSERT INTO _ErrorItemToKnowledgeTag (A, B) VALUES (?,?)", (item_id, tag_id)
        )
        inserted.append((qid, item_id))
        print(f"{qid}: 已插入 {item_id}")

    db.commit()

    # 4. 验证: 本 source 总数、日期类型、标签关联
    total = c.execute("SELECT count(*) FROM ErrorItem WHERE source=?", (args.source,)).fetchone()[0]
    bad_dates = c.execute(
        "SELECT count(*) FROM ErrorItem WHERE source=? AND (typeof(createdAt)!='integer' OR typeof(updatedAt)!='integer')",
        (args.source,),
    ).fetchone()[0]
    tagged = c.execute(
        "SELECT count(*) FROM ErrorItem e JOIN _ErrorItemToKnowledgeTag t ON t.A=e.id"
        " WHERE e.source=? AND t.B=?", (args.source, tag_id),
    ).fetchone()[0]
    print(f"完成：插入 {len(inserted)} 条")
    for qid, iid in inserted:
        print(" -", qid, iid)
    print(f"验证: source 总数 {total} | 非整数日期 {bad_dates} | 带标签 {tagged}")
    assert bad_dates == 0, "存在非整数日期记录！"
    db.close()


if __name__ == "__main__":
    main()
