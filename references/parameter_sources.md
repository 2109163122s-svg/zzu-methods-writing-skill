# 参数来源定位符规范

三种定位符，`extract` 自动产出，人工写 draft 时照抄即可。核心原则：**读的人能凭它一步跳回原文**。

---

## 1. `key:<点路径>` —— 结构化配置

适用：JSON / YAML / TOML / INI / .env。

```
key:train.batch_size          → config.yaml 里 train: 下的 batch_size
key:model.optimizer.name      → 嵌套两层
key:data.splits.train         → 划分比例
key:experiment.seed           → 顶层 experiment 段的 seed
```

**要点**
- 路径用 `extract` 给出的原样值，不要手改大小写。
- 列表元素用 `[i]`：`key:augment.transforms[0]`。
- 配置文件里同名键出现在两个段（如 `model.name` 与 `data.name`）时，`name` 会带 `target` 区分，`source` 仍写完整路径。

**反例**：`key:batch_size`（漏掉 `train.` 段，解析会失败）；`key:train/batch_size`（分隔符错）。

---

## 2. `line:<n>` / `line:<a>-<b>` —— 日志与代码

适用：`.log` / `.out` / `.jsonl` / `.py` / `.sh`。

```
line:2                        → train.log 第 2 行
line:12-14                    → 第 12 至 14 行（区间）
```

**要点**
- 行号按 `\n` 计，从 1 开始；不要用编辑器折叠后的"显示行号"。
- 同时给 `quote`，脚本会把引文与那一行做逐字比对；行号对但引文不在该行，照样报 `evidence_not_verbatim`。
- 日志被截断/轮转后行号会漂移，重新跑一次 `extract` 取新行号。

**反例**：`line:0`（越界）；把 `line:2` 指向的日志行写成另一行的 `quote`。

---

## 3. `quote:<片段>` —— 表格与散文化材料

适用：Markdown 表格、README、数据说明等没有稳定键路径的文件。

```
quote:224                     → 表格里"224"这个取值
quote:9600                    → 划分说明里的训练集规模
```

**要点**
- 片段要**唯一**且足够长（≥3 字符）；只用 `1` 这种会命中多处的片段不可靠。
- 匹配忽略空白差异，其余逐字。

**反例**：`quote:v1`（同时命中 `v1` 与 `v1.2`）。

---

## 4. 一份合格参数的完整写法

```json
{
  "name": "lr",
  "value": "3.0e-4",
  "unit": "1",
  "target": "train",
  "source": {
    "file": "config.yaml",
    "locator": "key:train.lr",
    "quote": "lr: 3.0e-4"
  }
}
```

- `value` 保留原始写法（`3.0e-4` 而不是 `0.0003`），比较时按数值归一。
- `quote` 是原文那一行，供人一眼核对。
- `unit` 无量纲写 `1`，不要留空——留空会触发 `unit_missing` 告警。

---

## 5. 怎么判断该信哪个来源

`extract` 给每条参数附 `confirmed_by[]` 与 `static_drift[]`：

| 情形 | 处置 |
|---|---|
| `confirmed_by` 同时含日志与脚本 | 值已被交叉证实，可直接写正文 |
| 只有配置、无交叉确认 | 可写，但在 `changes[]` 注明"仅配置声明，未在日志中出现" |
| `static_drift` 非空（如配置 64、日志 32） | 正文取配置值并注明实测值，写进 `uncertainty[]` |
| `conflict=true`（两份配置不一致） | 取主配置，冲突双方写进 `uncertainty[]`，不得静默择一 |
| 材料里完全没有 | 正文写 `[待确认]`，登记 `unanswered_parts`，**不许估一个合理值** |
