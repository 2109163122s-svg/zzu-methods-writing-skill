# 写作09｜方法与实验章节写作 Skill

把配置文件、训练日志、启动脚本与数据说明里的实验事实，整理成**可执行、可复算、可追溯**的方法与实验章节；每条参数带来源定位，每处缺口显式交还作者，不补造数值。

## 快速开始（零第三方依赖）

```bash
# 1. 清点材料
python3 scripts/methods_tool.py inspect --input-dir /input --out work/brief.json

# 2. 抽取参数与来源（配置/日志/脚本/数据说明）
python3 scripts/methods_tool.py extract --input-dir /input --out work/params.json

# 3. 写 draft.json（六要素，参数直接搬 params.json 的条目）

# 4. 校验，修到 rc=0
python3 scripts/methods_tool.py check --draft work/draft.json --case /input/case.json \
  --input-dir /input --params work/params.json --out work/qa.json --strict

# 5. 装配 + 契约自检
python3 scripts/methods_tool.py finalize --case /input/case.json --draft work/draft.json \
  --params work/params.json --input-dir /input --out output/result.json
python3 scripts/methods_tool.py validate --case /input/case.json --result output/result.json
```

产出三件套：`result.json`（全契约）、`methods_and_experiments.md`（可编辑稿件）、`parameter_table.csv`（人可直接核对）。

## 目录

| 路径 | 内容 |
|---|---|
| `SKILL.md` | 用途、硬规则、五步流程、契约与失败模式（Agent 入口） |
| `scripts/methods_tool.py` | 单一工具，6 个子命令：inspect / extract / init / check / finalize / validate |
| `scripts/selftest.py` | 11 组回归，含 13 个对抗样例与 fail-open 回归 |
| `references/element_checklist.md` | 六要素字段清单与对应检查码 |
| `references/parameter_sources.md` | 定位符（key:/line:/quote:）写法与反例 |
| `references/question_list.md` | 缺口追问清单模板（交作者确认） |
| `references/failure_modes.md` | 常见失败与处置 |
| `examples/case.example.json` | 合成案例的输入契约（output_contract） |
| `examples/mini_case/` | 合成案例材料：config.yaml / train.log / run_train.sh / data_readme.md |
| `examples/mini_output/` | **示意输出**（EXAMPLE ONLY，非任何正式案例答案，不代表基准成绩） |
| `environment/resources.yaml` | 资源入口与运行声明 |

## 能力与边界

**能做**：从 JSON/YAML/TOML/INI/.env 配置、行式日志（含 JSON Lines）、Python/Shell 代码（argparse 默认值、`--flag value`、seed 设置、大写常量）、Markdown 参数表里抽取参数；给出键路径或行号定位；区分"声明参数"与"观测指标"；交叉确认（配置 vs 日志 vs 脚本）；静态参数漂移告警；13 维确定性校验；契约兜底与产物清单。

**不做**：不联网核 DOI/文献真伪；不 OCR 扫描版 PDF；不替作者选超参；不生成实验结果（`metrics_observed` 只转录日志已有指标）。

## 示例说明（重要）

`examples/mini_output/` 是**合成小案例**（DemoSet / ResNet-50 的假数据）跑出来的示意输出，用于说明字段形状与校验结果，`result.json` 首行有 `_example_notice` 标记。它不是正式案例的答案，也不是任何基准成绩。

复现这份示例：

```bash
python3 scripts/methods_tool.py finalize --case examples/case.example.json \
  --draft <按 element_checklist 写出的 draft.json> --input-dir examples/mini_case \
  --out /tmp/out/result.json
```

## 运行环境

- Python 3.8+，仅标准库（无 pip 依赖、无系统工具依赖）。
- 单次运行内存 < 100 MB；`extract` 对 2 MB 以上的单文件只读前 2 MB。
- 所有解析失败均降级为 `warnings[]`，不会中断流程。

## 维护

- 版本：`1.0.0`（`environment/resources.yaml` 与 `methods_tool.VERSION` 同步）。
- 改检查规则时，同步更新 `SKILL.md` 的硬规则表与 `references/element_checklist.md`，并跑 `scripts/selftest.py`；示例输出需重生成，`selftest` 第 10 组会比对示例与实跑的键集合。
- 新增检查维度时，在 `run_checks()` 的 `dims` 列表登记，否则不会出现在 `verification.checks[]`。
