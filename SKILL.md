---
name: weekly-skill
description: Evidence-grounded Methods and Experimental Section writing skill. Extracts parameters, datasets, baselines and environment facts from configs, logs and code with file/line locators, aligns every number in the manuscript with that table, flags declared-versus-observed drift, and refuses to fill gaps with invented values. Emits an editable manuscript, a parameter table with sources, and a full-contract result.json.
---

# 写作09｜方法与实验章节写作（Evidence-Grounded Methods）

把散落在配置文件、训练日志、启动脚本与数据说明里的实验事实，整理成**可执行、可复算、可追溯**的方法与实验章节；每一条参数都带来源定位，每一处缺口都显式交还作者，**不补造任何数值**。

## 一、这个 Skill 解决的问题

基础 Agent 写方法章节的通病是"读起来通顺、复现不了"：步骤被压成一句、训练/验证/测试条件串台、参数凭印象写、数据集版本含混、对照不同预算却直接比较。本 Skill 把章节写作拆成**抽取 → 对齐 → 校验 → 装配**四段，并用确定性脚本把四类错误挡在交付之前：

| 病 | 本 Skill 的处置 |
|---|---|
| 正文出现材料里没有的数 | 正文每个小数/科学计数/带单位或 ≥1000 的整数，必须能在参数表、数据集、证据中找到 |
| 参数凭印象写 | 每条参数必须带 `file + locator + quote`，脚本回读原文比对取值 |
| 正文与参数表打架 | 同名参数在正文附近出现的数必须等于表里的值 |
| 配置说 64、日志跑 32 | 静态参数（batch_size/seed/epochs 等）跨材料不一致时告警 |
| 缺材料就编 | 缺口写 `[待确认]`，并在 `unanswered_parts[]` 登记，二者数量必须匹配 |

## 二、适用条件与边界

**适用**：有真实材料（配置文件、日志、脚本、数据说明、方法草稿）的论文方法/实验章节撰写与改写，中英文均可。

**不适用/不做**：
- 不联网核验 DOI 或文献真实性；不判断论文结论是否正确。
- 不做 PDF 的 OCR / 版面还原：扫描版 PDF 只登记文件，参数需人工核对后写入 `source`。
- 不替作者决定"应该用什么超参"：材料没有的值一律留空并登记，不猜测、不推荐。
- 不生成实验结果：`metrics_observed` 只转录日志里已有的指标。

## 三、硬规则（11 条，全部由脚本判定）

| # | 规则 | 违反时的错误码 |
|---|---|---|
| 1 | 正文数值必须能在结构化字段中找到来源 | `number_not_traceable` |
| 2 | 每条参数必须有 `source.file` + 定位符 | `param_source_missing` |
| 3 | 定位符必须能在输入中解析到 | `param_source_unresolved` |
| 4 | 参数值必须等于来源处的值 | `param_value_mismatch` |
| 5 | 正文同名参数附近的数必须等于表中值 | `prose_param_mismatch` |
| 6 | 证据引文必须逐字出现在来源文件中 | `evidence_not_verbatim` |
| 7 | 数据集必须有 `version`；`split` 之和须等于总数或 100% 或 1.0 | `dataset_version_missing` / `split_sum_mismatch` |
| 8 | 每条对照必须有 `same_budget`；缺版本/指标告警 | `baseline_budget_unknown` / `baseline_version_missing` |
| 9 | 限制必须指向具体失效场景（含"当/在…时/若"与"失效/退化/不适用"） | `limitation_generic` |
| 10 | 正文不得含 TODO/TBD/待填等占位符 | `placeholder_found` |
| 11 | 同一份内容不得同时塞进两个顶层字段 | `duplicate_payload` |

补充约定：
- 缺口统一写 `[待确认]`，并在 `unanswered_parts[]` 逐条登记（含 `why`）；标记数多于登记数即报错 `gaps_untracked`。
- 存在 `seed` 参数时，`reproducibility.seeds` 不得为空（`seed_not_carried`）。
- 显著性阈值（`p < 0.05`）属报告惯例，不计入"未溯源数值"。

## 四、五步执行流程

> 预算：64 次模型请求 / 900 秒 / 每次响应 16384 token。建议先落骨架再增量改进。

```bash
SKILL_DIR="/skills/weekly-skill"
[ -f "$SKILL_DIR/scripts/methods_tool.py" ] || SKILL_DIR="$(cd "$(dirname "$(find /skills /app -maxdepth 4 -name 'methods_tool.py' 2>/dev/null | head -n 1)")/.." && pwd)"
mkdir -p /app/work /app/output
```

### Step 1　清点材料
```bash
python3 "$SKILL_DIR/scripts/methods_tool.py" inspect --input-dir /input --out /app/work/brief.json
```
看 `by_kind`：有 config/log/code 就能自动抽参；只有 pdf/other 时直接进入"缺口登记"路线，不要凭空写参数。
`case.json` 与 `task.md` 是平台控制文件，脚本登记为 `control`，不参与抽参（否则会把 `max_tokens`、`min_chars` 这类预算字段写进实验参数）。

### Step 2　抽取参数与来源
```bash
python3 "$SKILL_DIR/scripts/methods_tool.py" extract --input-dir /input --out /app/work/params.json
```
产出 `parameters[]`（含 `sources[]`、`confirmed_by[]`、`static_drift[]`）与单列的 `metrics_observed[]`。
- `confirmed_by` 非空 = 配置值被日志或脚本交叉证实，可直接写进正文。
- `conflict=true` = 两份配置对同一键给出不同值：以配置文件为准，把冲突写进 `uncertainty[]`，不要择一沉默。
- `static_drift` 非空 = 声明值与实测值不一致，必须写进 `uncertainty[]` 并在正文说明。

### Step 3　生成草稿 `draft.json`
```bash
python3 "$SKILL_DIR/scripts/methods_tool.py" init --case /input/case.json \
  --params /app/work/params.json --out /app/work/draft.json
```
`init` 会把 `params.json` 的条目**机械搬进 `parameters[]` 并保留 `source`**（冲突/漂移自动写进 `uncertainty[]`），省掉手工转录。随后在 draft 里补：正文 `methods_and_experiments`、`steps`、`datasets`、`baselines`、`experimental_setup`、`reproducibility`、`limitations`、`evidence` 与缺口 `unanswered_parts`。字段清单见 `references/element_checklist.md`。

### Step 4　确定性校验（必须跑）
```bash
python3 "$SKILL_DIR/scripts/methods_tool.py" check --draft /app/work/draft.json \
  --case /input/case.json --input-dir /input --params /app/work/params.json \
  --out /app/work/qa.json --strict
```
- `rc=1` 表示存在 `errors[]`，**逐条修到 `rc=0` 再进入 Step 5**。
- `warnings[]` 不阻断，但每条都要在 `uncertainty[]` 里给出处置（改写或说明保留理由）。
- 13 个检查维度：要素覆盖、数值溯源、正文-表格对齐、来源落地、数据集一致性、对照可比、复现完整、限制具体、占位符、缺口登记、重复载荷、产物清单、来源冲突。

### Step 5　装配与自检
```bash
python3 "$SKILL_DIR/scripts/methods_tool.py" finalize --case /input/case.json \
  --draft /app/work/draft.json --params /app/work/params.json --input-dir /input \
  --out /app/output/result.json
python3 "$SKILL_DIR/scripts/methods_tool.py" validate --case /input/case.json \
  --result /app/output/result.json
```
`finalize` 产出三件套：`result.json`、`methods_and_experiments.md`（可继续编辑的稿件）、`parameter_table.csv`（人可直接核对）。

**退出码只表示"结果有没有写出来"（0 = 已写出）；合格与否看 `result.json` 的 `status` / `overall`。** 这样即使存在硬错误，部分交付也不会被上层当成运行失败而丢弃。

**`--qa` 是可选的：不传时 finalize 会自己对草稿重跑一遍检查，不会默认放行**（`verification.qa_source="internal"` 即表示内部重跑）。传了外部 qa 报告则以报告为准。

**没有草稿也不空手退出**：`--draft` 缺失或路径不可读时，`finalize` 会现场重抽参数，落一份 `partial` 结果（参数表 + `[待确认]` 缺口清单 + 可编辑稿件），`status_reason` 写明走了兜底；绝不因缺一个中间文件而让平台拿到 0 字节。

## 五、输出契约

`result.json` 固定字段：

| 字段 | 含义 |
|---|---|
| `case_id` / `status` / `case_status` / `overall` / `status_reason` | 运行状态；`overall=fail` 时 `status` 不得为 `success` |
| `methods_and_experiments` | 章节正文（Markdown，可编辑） |
| `steps[]` | `{id, action, input, output, decision, source}`，≥3 步 |
| `parameters[]` | `{name, value, unit, target, source{file,locator,quote}}` |
| `datasets[]` | `{name, version, size, split, split_ratio, preprocessing, purpose, seed, source}` |
| `baselines[]` | `{name, version, same_budget, metric, statistic, source}` |
| `experimental_setup` | 硬件/软件/重复次数/是否分离训练验证测试 |
| `reproducibility` | `{code_version, environment, command, data_access, seeds}` |
| `limitations[]` | 每条指向具体失效场景 |
| `evidence[]` | 非参数类断言 → 来源（参数自身的来源放在 `parameters[].source`，不重复登记） |
| `unanswered_parts[]` | `{item, why}`，与正文 `[待确认]` 一一对应 |
| `verification.checks[]` | 13 维 `pass`/`warn`/`fail`（另有 `skipped`、`n/a`） |
| `artifacts[]` | 三件套的真实路径 |

契约里出现未预设的键时，按声明类型兜底（`string→""`、`array→[]`、`object→{}`、`number→0.0`），**不留 `null`**；`unanswered_parts` 会记录哪些键没有内容可填。`output_contract` 兼容 dict、字段数组、`fields`/`properties` 嵌套三种写法；整份契约缺失时按标准 20 键输出，保证下游仍能读到结构。

### 状态语义

| 状态 | 含义 |
|---|---|
| `success` + `pass` | 无 error、无 warning |
| `success` + `warn` | 无 error，有 warning（已写入 `uncertainty[]`） |
| `partial` + `fail` | 有 error：稿件仍写出，但明确标注不合格，不得当作完稿 |
| `refused` + `n/a` | 材料不足以支撑章节（目录为空/全部无文本层），不生成内容 |

## 六、定位符写法

| 形式 | 用法 | 示例 |
|---|---|---|
| `key:<点路径>` | JSON/YAML/TOML/INI 配置键 | `key:train.batch_size` |
| `line:<n>` 或 `line:<a>-<b>` | 日志/代码的第 n 行（可给区间） | `line:2` |
| `quote:<片段>` | 表格或散文中的原文片段 | `quote:224` |

`quote` 字段用于逐字核对，必须能从文件中原样找到（忽略空白差异）。写法示例见 `references/parameter_sources.md`。

## 七、失败模式与处置

| 现象 | 处置 |
|---|---|
| `/input` 为空或只有图片/扫描件 | `finalize --status refused --reason "..."`，不生成章节 |
| 配置与日志的静态参数不一致 | 以配置为准，正文注明实测值，写进 `uncertainty[]` |
| 两份配置互相冲突 | 不择一沉默：取主配置，冲突双方写进 `uncertainty[]` |
| 数据集没有版本号 | 正文写 `[待确认]`，登记 `unanswered_parts`，不得自拟版本 |
| 时间/预算不足 | 先 `init` 落骨架 → 写部分章节 → `finalize`（会先落一版 `partial` 结果），再增量补 |
| 没有 `draft.json` 或文件损坏 | 直接 `finalize`：会重抽参数并落 `partial`（带 `[待确认]` 缺口），`status_reason` 标注兜底 |
| 脚本报 `param_source_unresolved` | 定位符写错或文件不在输入里；改成实际路径与行号，不要删掉 source 了事 |

更多案例见 `references/failure_modes.md`。

## 八、自查（交付前 30 秒）

```bash
python3 "$SKILL_DIR/scripts/selftest.py"     # 16 组回归，含 13 个对抗样例
```
若只想验证本次产物：`validate` 返回 `valid:true`，且 `result.json` 的 `verification.checks` 无 `fail`。
