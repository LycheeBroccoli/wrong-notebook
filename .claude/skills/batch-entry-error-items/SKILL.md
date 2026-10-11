---
name: batch-entry-error-items
description: 批量录入错题到错题本（dev.db ErrorItem）。只要用户给出一份复习卷/练习卷/解答文稿（md 或 docx），要求把题目批量录入、导入、上传到错题本，就必须用本技能。涵盖：多解法分节格式、绿色对照旁批、题干标号与小问换行排版、docx 图片提取、入库脚本调用、幂等与验证、分批审批流程。即使用户只说"把这卷录进去""录入xx卷错题""继续批量录入"，也应触发。
---

# batch-entry-error-items：错题批量录入

把一份卷子的题目（常含两份不同模型的解答稿）批量录入 `prisma/dev.db` 的 `ErrorItem` 表的固定流程。

## 为什么存在这个技能

每次批量录入都涉及四层坑：内容格式（多解法分节/对照旁批）、排版（编辑框有限，小问必须换行）、数据库（Prisma SQLite 路径、日期类型、多对多表名）、流程节奏（试点→审批→批量）。这些坑在复习卷155 实战中全部踩过并固化，本技能照清单执行，避免重踩。

## 核心规则

**拿到录入任务后，第一动作是按本流程建目录和脚本调用格式，而不是现写 sqlite 语句或临时决定格式。** 所有格式规范是用户明确要求过的，不可省略、不可"优化"。

## 一、内容结构规范

每题一个 md 文件 `<qid>.md`（q1.md、q24.md…，**题号不补零**），三段式：

```markdown
<!-- questionText -->
**第N题**　<权威稿还原的题干>

<!-- answerText -->
<短答案，多问按 (n) 换行>

<!-- analysis -->
# 解法一【模型名】

> <em class="text-green-700 dark:text-green-400">**两稿对照**：…</em>

<解法一正文：### 步骤、$$ 公式（独占行）、> 旁批、> 脚注 blockquote>

# 解法二【模型名】

> <em class="text-green-700 dark:text-green-400">**两稿对照**：…</em>

<解法二正文>
```

- **解法标题**：`# 解法N【模型名】`，模型名写全（如【DS41Flash】【GLM53Flash】），不写裸 ds/glm
- **绿色对照旁批**：每种解法开头必须有，模板原样用（上面 blockquote 一行），内容说明：两稿答案是否一致、路径差异、分歧/笔误。写法参照库里 c1a12b683b49dbg5x2yjwkqw 等条目
- **`\boxed` 只框最终答案行**（`**答**：$\boxed{...}$`），推导步骤不框
- **两稿解答必须逐一比对**：不一致处（含题面笔误、答案分歧）及时汇报用户，不得静默取舍。真分歧（如开放题多解）两稿各自保留原稿写法
- **题干冲突以权威稿（通常是含 dpi 裁图核对的稿）为准**；不改写任何一方解法内容；源稿笔误只做最小修复（如 glm 的 `$-` 列表起始改 `- `）；权威稿表格算术笔误保留原表、表后加 ⚠️ blockquote 指出
- 脚注/旁批/⚠注明统一 blockquote（`> ` 前缀），规避 remark-gfm 丢脚注问题（见 memory `remark-gfm-drops-unreferenced-footnotes`）

## 二、排版规范（编辑框尺寸有限）

- 题干开头标号：`**第N题**　`（粗体+全角空格），N 不补零
- **编号小问 (1)(2)(3)、①②③、选择题选项：题干与 answerText 中每个单独另起一行**。注意句号后接 (n) 的也要断（正则先按 `[^。\n]` 再补 `。` 后情况，参考复习卷155 Q24/Q45 的两遍处理）
- 块级 `$$` 必须独占一行；`\begin{aligned}` 各自独占行（见 memory `latex-block-delimiter-must-be-own-line`）；表格内 `|` 转义 `\\|`；全文无 TAB
- **行内公式 `$...$` 内禁嵌 `\(` `\)`**——KaTeX "Can't use '\(' in math mode" 会整式渲染失败（复习卷155 Q18 实际踩过）
- 无编号的长题干（材料题）：断行位置不确定时**先问用户**，勿自作主张

## 三、流程规范（用户审批节奏）

1. **试点先行**：第一批只录 1 道常规题 + 带图题等特殊情形各一，每录一题停下，给详情页链接（`http://localhost:3000/error-items/<id>`）等用户目视审核
2. 试点通过后**批量**，每批 5~8 题；每批完成后**汇报两稿一致性比对结果**（重点：真分歧、源稿笔误、旧答案勘误），停下等审批
3. 用户手工改过库中内容（换行/修订）后，**以库为准**——批量改格式时精确匹配→失败模糊匹配→仍失败只改库不动 md，绝不拿旧 md 覆盖库
4. 所有录入完成后用户抽检，重点检查带图题、多解题、题面订正题

## 四、入库与验证

脚本：`python .claude/skills/batch-entry-error-items/insert_error_items.py`

```bash
python .claude/skills/batch-entry-error-items/insert_error_items.py \
  --source "2026.10.20数学复习卷156" \
  --tag "8年级上学期10月复习" \
  --items-dir tmp/review156/items \
  --image q24=tmp/review156/media/image54.png \
  q1 q2 q3 q4 q5
```

脚本内置（勿改）：数学 subjectId `cmsaj7ttp0003xnl83dubsa0l`、USER_ID、标签自动创建、备份 `prisma/dev.db.bak-<source>`、幂等查重（source+题干前30字符）、三段标记/双解法标题/`$$` 独占行/无 TAB/`\(` 嵌套断言、日期 epoch 毫秒整数+回读验证。

**关键禁令**：
- **改过题干后勿重跑插入脚本**——查重按题干前 30 字符，改了题干查不到旧条目会插入重复。改题干/答案直接 sqlite UPDATE（写后回读验证）
- 日期必须整数毫秒，禁文本（Prisma P2023 教训，见 memory `query-geogebra-updatedat-text-bug`）；禁手打内联 SQL UPDATE 日期
- 多对多表名是 `_ErrorItemToKnowledgeTag`（A=ErrorItem, B=KnowledgeTag），不是 `_ErrorItemTags`
- docx 图片：`unzip -o 卷子.docx "word/media/*.png" -d tmp/<批次>/media/`，originalImageUrl 存 base64 data URI；同图多次出现取大文件
- Windows Git Bash：`python` 命令（禁 python3）；临时文件用仓库内相对路径（勿 `/tmp`）；db 用绝对路径打开（Prisma `file:./dev.db` 相对 schema.prisma 目录解析，见 memory `prisma-sqlite-path-resolution`）

## 五、验证清单（每批入库后）

- 脚本自动打印并断言：source 总数、非整数日期 0、带标签条数
- 汇报两稿比对结果（见流程规范 2）
- 给用户 2~3 个详情页链接供目视审核（挑改动大/多解/带图的题）

## 边界

- 本技能只管录入；单条错题的 GeoGebra 指令查询/修改走 `query-geogebra` skill
- 改库前如无该批次备份，先备份（脚本首跑自动做）
- 用户说"保持现状"的题（如不断行的长题干）记下来，后续同类直接跳过
