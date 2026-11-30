#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""写作09 回归与对抗测试：抽取 / 校验 / 装配 / 契约。

运行：python3 scripts/selftest.py
全部用例离线执行，不联网、不写系统目录。
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import methods_tool as M  # noqa: E402

PASS, FAIL = [], []


def run_cli(args):
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        try:
            rc = M.main([str(a) for a in args])
        except SystemExit as exc:
            rc = int(exc.code or 0)
    return rc, buf.getvalue(), err.getvalue()


def case(name, fn):
    try:
        fn()
        PASS.append(name)
        print(f"  PASS  {name}")
    except AssertionError as exc:
        FAIL.append((name, str(exc)))
        print(f"  FAIL  {name}: {exc}")
    except Exception as exc:  # noqa: BLE001
        FAIL.append((name, f"{type(exc).__name__}: {exc}"))
        print(f"  ERROR {name}: {type(exc).__name__}: {exc}")


# ---------------------------------------------------------------- 固定装置

CONFIG = """model:
  name: resnet50
  dropout: 0.1
train:
  optimizer: adamw
  lr: 3.0e-4
  weight_decay: 0.05
  batch_size: 64
  epochs: 30
  warmup_epochs: 3
  seed: 42
data:
  name: DemoSet
  version: v1.2
  size: 12000
  splits:
    train: 0.8
    val: 0.1
    test: 0.1
"""

LOG = """2026-11-20 09:00:01 INFO start run_id=demo-01 seed=42 device=A100-80GB
2026-11-20 09:00:02 INFO epoch=1 step=150 loss=0.842 lr=3.0e-4 batch_size=64
2026-11-20 09:12:44 INFO epoch=30 step=4500 loss=0.214 lr=1.0e-5 batch_size=64
2026-11-20 09:12:50 INFO eval test_acc=0.8731 latency_ms=12.4
"""

SH = """#!/usr/bin/env bash
set -euo pipefail
python3 train.py --config config.yaml --batch-size 64 --lr 3e-4 --seed 42
"""

DATA_MD = """# DemoSet v1.2 数据说明

| 参数 | 取值 | 说明 |
|---|---|---|
| num_classes | 10 | 类别数 |
| image_size | 224 | 输入边长（像素） |
"""

MD = """## 3 方法

### 3.1 数据与划分
实验使用 DemoSet v1.2，共 12000 个样本，10 个类别，输入统一缩放至 224x224。按 0.8/0.1/0.1 的比例划分，得到训练集 9600、验证集 1200、测试集 1200，划分前固定随机种子 42。

### 3.2 训练设置
主干为 ResNet-50（ImageNet 预训练），dropout 设为 0.1。优化器为 AdamW，学习率 3.0e-4，权重衰减 0.05，批大小 64，训练 30 轮，前 3 轮线性预热。全部实验在单张 A100-80GB 上完成，软件环境为 PyTorch 2.1.0。

### 3.3 操作步骤
1. 读取 config.yaml，校验 batch_size 与 seed 与日志一致；
2. 按 split 划分数据，固定 seed 后打乱训练集；
3. 执行 run_train.sh，每轮记录 loss 与学习率；
4. 训练结束后在测试集上评测，输出 test_acc 与单样本延迟。

### 3.4 对照与评价
与基线 ResNet-50（无预训练，v1.0）在同一数据划分与同一预算下对比，评价指标为测试集准确率，报告 3 次重复的均值。

### 3.5 复现与限制
复现代码版本为 git 7c1f9ab，环境 python 3.10 + torch 2.1.0，命令为 bash run_train.sh。限制：当输入分辨率偏离 224 时，位置编码失配会导致准确率下降约 4 个百分点，本方法不适用于任意尺度输入；当训练样本少于 1000 时，BatchNorm 统计量不稳定，结果不可靠。
"""


def param(name, value, unit, target, file, locator, quote):
    return {"name": name, "value": value, "unit": unit, "target": target,
            "source": {"file": file, "locator": locator, "quote": quote}}


def good_draft():
    return {
        "case_id": "mini-demo",
        "methods_and_experiments": MD,
        "steps": [
            {"id": "S1", "action": "读取 config.yaml，核对 batch_size 与 seed", "input": "config.yaml",
             "output": "已校验配置", "decision": "不一致则停止",
             "source": {"file": "config.yaml", "locator": "key:train.batch_size", "quote": "batch_size: 64"}},
            {"id": "S2", "action": "按比例划分数据并固定随机种子", "input": "DemoSet v1.2",
             "output": "train/val/test 索引", "decision": "划分之和须等于总数",
             "source": {"file": "config.yaml", "locator": "key:data.splits.train", "quote": "train: 0.8"}},
            {"id": "S3", "action": "执行训练脚本，逐轮记录 loss 与学习率", "input": "run_train.sh",
             "output": "checkpoint 与日志", "decision": "NaN 则中止",
             "source": {"file": "run_train.sh", "locator": "line:3", "quote": "python3 train.py"}},
            {"id": "S4", "action": "在测试集评测并记录延迟", "input": "checkpoint",
             "output": "test_acc 与延迟", "decision": "重复 3 次取均值",
             "source": {"file": "train.log", "locator": "line:4", "quote": "test_acc=0.8731"}},
        ],
        "experimental_setup": {"hardware": "1x A100-80GB", "software": "Python 3.10, PyTorch 2.1.0",
                               "train_val_test_separated": True, "repeats": 3},
        "parameters": [
            param("batch_size", "64", "1", "train", "config.yaml", "key:train.batch_size", "batch_size: 64"),
            param("lr", "3.0e-4", "1", "train", "config.yaml", "key:train.lr", "lr: 3.0e-4"),
            param("weight_decay", "0.05", "1", "train", "config.yaml", "key:train.weight_decay", "weight_decay: 0.05"),
            param("epochs", "30", "epoch", "train", "config.yaml", "key:train.epochs", "epochs: 30"),
            param("warmup_epochs", "3", "epoch", "train", "config.yaml", "key:train.warmup_epochs", "warmup_epochs: 3"),
            param("dropout", "0.1", "1", "model", "config.yaml", "key:model.dropout", "dropout: 0.1"),
            param("seed", "42", "1", "train", "config.yaml", "key:train.seed", "seed: 42"),
            param("image_size", "224", "px", "data", "data_readme.md", "quote:224", "224"),
            param("num_classes", "10", "class", "data", "data_readme.md", "quote:10", "10"),
        ],
        "datasets": [{
            "name": "DemoSet", "version": "v1.2", "size": 12000,
            "split": {"train": 9600, "val": 1200, "test": 1200},
            "split_ratio": {"train": 0.8, "val": 0.1, "test": 0.1},
            "preprocessing": "Resize 224x224, 归一化", "purpose": "训练/选模/评测", "seed": 42,
            "source": {"file": "config.yaml", "locator": "key:data.version", "quote": "version: v1.2"},
        }],
        "baselines": [{
            "name": "ResNet-50 (scratch)", "version": "v1.0", "same_budget": True,
            "metric": "test accuracy", "statistic": "mean of 3 runs",
            "source": {"file": "train.log", "locator": "line:4", "quote": "test_acc=0.8731"},
        }],
        "reproducibility": {
            "code_version": "git 7c1f9ab",
            "environment": "python 3.10, torch 2.1.0, CUDA 12.1",
            "command": "bash run_train.sh",
            "data_access": "DemoSet v1.2 由作者提供",
            "seeds": [42],
        },
        "limitations": [
            "当输入分辨率偏离 224 时，位置编码失配导致准确率下降约 4 个百分点，不适用于任意尺度输入。",
            "当训练样本少于 1000 时，BatchNorm 统计量不稳定，结果不可重复。",
        ],
        "evidence": [
            {"claim": "训练使用单卡 A100-80GB",
             "source": {"file": "train.log", "locator": "line:1", "quote": "device=A100-80GB"}},
            {"claim": "测试集指标用于最终评测",
             "source": {"file": "train.log", "locator": "line:4", "quote": "eval test_acc=0.8731"}},
        ],
        "unanswered_parts": [],
        "uncertainty": ["基线 v1.0 的训练轮数材料未给出"],
        "changes": [{"item": "batch_size", "change": "配置与日志一致，未改写"}],
    }


CASE = {"case_id": "mini-demo", "output_contract": {
    "methods_and_experiments": {"type": "string"},
    "parameters": {"type": "array"},
    "datasets": {"type": "array"},
    "baselines": {"type": "array"},
    "limitations": {"type": "array"},
    "unanswered_parts": {"type": "array"},
}}


def build_fixture(root: Path, batch_in_log: str = "64"):
    (root / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (root / "train.log").write_text(LOG.replace("batch_size=64", f"batch_size={batch_in_log}"), encoding="utf-8")
    (root / "run_train.sh").write_text(SH, encoding="utf-8")
    (root / "data_readme.md").write_text(DATA_MD, encoding="utf-8")


def run_checks(draft, input_dir, params_path=None):
    qa, casef = Path(input_dir) / "_qa.json", Path(input_dir) / "_case.json"
    M.dump_json(casef, CASE)
    args = ["check", "--draft", Path(input_dir) / "_draft.json", "--out", qa,
            "--case", casef, "--input-dir", input_dir, "--strict"]
    if params_path:
        args += ["--params", params_path]
    M.dump_json(Path(input_dir) / "_draft.json", draft)
    rc, _, _ = run_cli(args)
    return rc, M.load_json(qa)


def codes(rep):
    return [e["code"] for e in rep["errors"]] + [w["code"] for w in rep["warnings"]]


# ---------------------------------------------------------------- 用例

def t_inspect(tmp):
    out = tmp / "brief.json"
    rc, _, _ = run_cli(["inspect", "--input-dir", tmp / "in", "--out", out])
    assert rc == 0, f"rc={rc}"
    b = M.load_json(out)
    kinds = b["by_kind"]
    assert kinds.get("config") == 1 and kinds.get("log") == 1 and kinds.get("code") == 1, kinds
    assert b["readiness"]["has_doc"] is True


def t_extract(tmp):
    out = tmp / "params.json"
    rc, _, _ = run_cli(["extract", "--input-dir", tmp / "in", "--out", out])
    assert rc == 0, f"rc={rc}"
    d = M.load_json(out)
    names = {p["name"] for p in d["parameters"]}
    assert "batch_size" in names and "lr" in names, names
    bs = [p for p in d["parameters"] if p["name"] == "batch_size"][0]
    assert str(bs["value"]) == "64", bs["value"]
    assert len(bs["confirmed_by"]) >= 2, bs["confirmed_by"]  # 配置 + 日志/脚本交叉确认
    lr = [p for p in d["parameters"] if p["name"] == "lr"][0]
    assert str(lr["value"]) in ("3.0e-4", "0.0003"), lr["value"]
    assert d["summary"]["conflicts"] == 0, d["summary"]
    assert any(m["name"] == "test_acc" for m in d["metrics_observed"]), "观测指标未单列"


def t_extract_drift(tmp):
    """日志与配置的静态参数不一致时必须报 static_drift。"""
    in2 = tmp / "in2"
    in2.mkdir()
    build_fixture(in2, batch_in_log="32")
    out = tmp / "p2.json"
    run_cli(["extract", "--input-dir", in2, "--out", out])
    d = M.load_json(out)
    bs = [p for p in d["parameters"] if p["name"] == "batch_size"][0]
    assert bs["static_drift"], bs
    assert d["summary"]["static_drift"] >= 1, d["summary"]


def t_good_draft(tmp):
    rc, rep = run_checks(good_draft(), tmp / "in")
    assert rc == 0, f"rc={rc} {codes(rep)}"
    assert rep["error_count"] == 0, codes(rep)
    assert rep["warning_count"] == 0, codes(rep)
    assert len(rep["checks"]) == 13, len(rep["checks"])


def t_mutants(tmp):
    base = good_draft()
    hard_cases = [
        ("invent", lambda d: d.update({"methods_and_experiments": MD.replace("训练 30 轮", "训练 30 轮，最终误差 0.9312")}), "number_not_traceable"),
        ("prose_mismatch", lambda d: d.update({"methods_and_experiments": MD.replace("批大小 64", "批大小 32")}), "prose_param_mismatch"),
        ("no_source", lambda d: d["parameters"][0].pop("source"), "param_source_missing"),
        ("bad_file", lambda d: d["parameters"][0].__setitem__("source", {"file": "nope.yaml", "locator": "key:x", "quote": "x"}), "param_source_unresolved"),
        ("value_drift", lambda d: d["parameters"][0].__setitem__("value", "128"), "param_value_mismatch"),
        ("split_bad", lambda d: d["datasets"][0].__setitem__("split", {"train": 9600, "val": 1200, "test": 900}), "split_sum_mismatch"),
        ("placeholder", lambda d: d.__setitem__("methods_and_experiments", MD + "\nTODO: 补消融"), "placeholder_found"),
        ("not_verbatim", lambda d: d["evidence"][0].__setitem__("source", {"file": "train.log", "locator": "line:2", "quote": "device=A100-80GB"}), "evidence_not_verbatim"),
        ("empty_prose", lambda d: d.update({"methods_and_experiments": "太短"}), "missing_element"),
    ]
    warn_cases = [
        ("budget_unknown", lambda d: d["baselines"][0].pop("same_budget"), "baseline_budget_unknown"),
        ("limit_generic", lambda d: (d.__setitem__("limitations", ["受限于实验条件。"]), d.__setitem__("methods_and_experiments", MD.replace("少于 1000", "少于 12000"))), "limitation_generic"),
        ("gap_untracked", lambda d: d.__setitem__("methods_and_experiments", MD + "\n[待确认] 基线轮数。\n[待确认] 授权。"), "gaps_untracked"),
        ("duplicate", lambda d: d.__setitem__("steps_copy", copy.deepcopy(d["steps"])), "duplicate_payload"),
        ("no_baseline_warn", lambda d: (d.__setitem__("baselines", []), d.__setitem__("unanswered_parts", [])), "element_gap_declared"),
    ]
    missed = []
    for name, mut, expect in hard_cases:
        d = copy.deepcopy(base)
        mut(d)
        rc, rep = run_checks(d, tmp / "in")
        if expect not in codes(rep) or rc != 1:
            missed.append(f"{name}->{expect} got {codes(rep)} rc={rc}")
    for name, mut, expect in warn_cases:
        d = copy.deepcopy(base)
        mut(d)
        rc, rep = run_checks(d, tmp / "in")
        wcodes = {w["code"] for w in rep.get("warnings", [])}
        if expect not in wcodes or rc != 0:
            missed.append(f"{name}->warn:{expect} got {wcodes} rc={rc}")
    assert not missed, "; ".join(missed)


def t_fail_open(tmp):
    """未传 --qa 时，finalize 必须自己跑检查，不能默认放行（写作08 的教训）。"""
    d = good_draft()
    d["methods_and_experiments"] = MD.replace("训练 30 轮", "训练 30 轮，最终误差 0.9312")
    draft = tmp / "bad.json"
    out = tmp / "out_bad" / "result.json"
    M.dump_json(draft, d)
    rc, _, _ = run_cli(["finalize", "--case", tmp / "in" / "_case.json", "--draft", draft,
                        "--input-dir", tmp / "in", "--out", out])
    r = M.load_json(out)
    assert r["status"] == "partial" and r["overall"] == "fail", (r["status"], r["overall"])
    assert r["case_status"] == "incomplete", r["case_status"]
    assert r["verification"]["qa_source"] == "internal", r["verification"]
    assert rc == 0, f"rc={rc}（结果已写出即应返回 0，合格与否看 overall）"


def t_finalize(tmp):
    out_dir = tmp / "out_ok"
    draft = tmp / "good.json"
    M.dump_json(draft, good_draft())
    rc, _, _ = run_cli(["finalize", "--case", tmp / "in" / "_case.json", "--draft", draft,
                        "--input-dir", tmp / "in", "--out", out_dir / "result.json"])
    assert rc == 0, f"rc={rc}"
    r = M.load_json(out_dir / "result.json")
    assert r["status"] == "success" and r["overall"] == "pass", (r["status"], r["overall"])
    assert r["case_status"] == "complete", r["case_status"]
    arts = [a["path"] for a in r["artifacts"]]
    assert arts == ["result.json", "methods_and_experiments.md", "parameter_table.csv"], arts
    for a in arts:
        assert (out_dir / a).is_file(), f"缺产物 {a}"
    csv_text = (out_dir / "parameter_table.csv").read_text(encoding="utf-8")
    assert csv_text.startswith("name,value,unit,target"), csv_text[:60]
    assert "key:train.batch_size" in csv_text, "参数表丢了来源定位"
    rc2, _, _ = run_cli(["validate", "--case", tmp / "in" / "_case.json", "--result", out_dir / "result.json"])
    assert rc2 == 0, f"validate rc={rc2}"

    # --out-dir 与 result 不在同一目录时，artifacts 的相对路径仍须可解析
    split = tmp / "out_split" / "result.json"
    rc3, _, _ = run_cli(["finalize", "--case", tmp / "in" / "_case.json", "--draft", draft,
                         "--input-dir", tmp / "in", "--out", split, "--out-dir", tmp / "assets"])
    assert rc3 == 0, f"rc={rc3}"
    r2 = M.load_json(split)
    for a in r2["artifacts"]:
        assert (split.parent / a["path"]).is_file(), f"产物路径不可解析：{a}"
    rc4, _, _ = run_cli(["validate", "--case", tmp / "in" / "_case.json", "--result", split])
    assert rc4 == 0, f"分离目录时 validate rc={rc4}"


def t_contract_coerce(tmp):
    casef = tmp / "unknown.json"
    M.dump_json(casef, {"case_id": "u", "output_contract": {
        "zzz_list": {"type": "array"}, "zzz_obj": {"type": "object"},
        "zzz_num": {"type": "number"}, "zzz_str": {"type": "string"}}})
    out = tmp / "u.json"
    run_cli(["init", "--case", casef, "--out", out])
    r = M.load_json(out)
    assert r["zzz_list"] == [] and r["zzz_obj"] == {} and r["zzz_num"] == 0.0 and r["zzz_str"] == "", r
    assert sum(1 for v in r.values() if v is None) == 0, "契约键出现 null"


def t_refused(tmp):
    out = tmp / "refused.json"
    rc, _, _ = run_cli(["finalize", "--case", tmp / "in" / "_case.json", "--status", "refused",
                        "--reason", "输入材料缺失", "--out", out])
    r = M.load_json(out)
    assert rc == 0 and r["status"] == "refused" and r["overall"] == "n/a", (rc, r.get("status"))
    assert r["status_reason"] == "输入材料缺失", r["status_reason"]


def t_example_drift(tmp):
    """示例输出的键集合必须与真实产出一致（防止代码改了示例没跟上）。"""
    ex = ROOT / "examples" / "mini_output" / "result.json"
    assert ex.is_file(), "缺 examples/mini_output/result.json"
    example = M.load_json(ex)
    draft = tmp / "good.json"
    M.dump_json(draft, good_draft())
    out_dir = tmp / "out_ex"
    run_cli(["finalize", "--case", tmp / "in" / "_case.json", "--draft", draft,
             "--input-dir", tmp / "in", "--out", out_dir / "result.json"])
    real = M.load_json(out_dir / "result.json")
    missing = [k for k in real if k not in example]
    extra = [k for k in example if k not in real and k != "_example_notice"]
    assert not missing and not extra, f"示例缺 {missing} / 多 {extra}"


def t_robust(tmp):
    """空目录与异常输入不应崩溃。"""
    empty = tmp / "empty"
    empty.mkdir()
    rc, out, err = run_cli(["inspect", "--input-dir", empty, "--out", tmp / "e.json"])
    assert rc == 0, (rc, err)
    (empty / "weird.yaml").write_text("a: [1, 2\nb:\n  - x\n", encoding="utf-8")
    rc, _, _ = run_cli(["extract", "--input-dir", empty, "--out", tmp / "e2.json"])
    assert rc == 0, f"畸形 YAML 导致 rc={rc}"
    d = M.load_json(tmp / "e2.json")
    assert "warnings" in d


def t_control_skipped(tmp):
    """case.json / task.md 是平台控制文件，不得被当成实验材料抽出参数。"""
    in3 = tmp / "in3"
    in3.mkdir()
    build_fixture(in3)
    M.dump_json(in3 / "case.json", {
        "case_id": "case-x", "task": "Write the Methods section.",
        "output_contract": {"methods_and_experiments": {"type": "string", "min_chars": 400}},
        "budget": {"model_requests": 64, "seconds": 900, "max_tokens": 16384},
    })
    (in3 / "task.md").write_text("# 题面\n\n总分 100 分，预算 900 秒。\n", encoding="utf-8")
    out = tmp / "p3.json"
    rc, _, _ = run_cli(["extract", "--input-dir", in3, "--out", out])
    assert rc == 0, f"rc={rc}"
    d = M.load_json(out)
    names = {p["name"] for p in d["parameters"]}
    poison = {"max_tokens", "model_requests", "seconds", "min_chars", "task", "case_id"}
    assert not (poison & names), f"控制文件污染参数表：{sorted(poison & names)}"
    assert d["summary"]["by_kind"].get("control") == 2, d["summary"]
    kinds = {f["path"]: f["kind"] for f in d["files"]}
    assert kinds["case.json"] == "control" and kinds["task.md"] == "control", kinds


def t_contract_shapes(tmp):
    """契约支持 list、嵌套 fields 与缺失三种写法，均不得崩溃。"""
    list_case = tmp / "list_case.json"
    M.dump_json(list_case, {"case_id": "c1", "output_contract": [
        {"name": "methods_and_experiments", "type": "string"},
        {"name": "steps", "type": "array"},
        {"name": "status", "type": "string"}]})
    out = tmp / "l.json"
    rc, _, err = run_cli(["init", "--case", list_case, "--out", out])
    assert rc == 0, (rc, err)
    r = M.load_json(out)
    assert r["steps"] == [] and r["methods_and_experiments"] == "", r

    nested = tmp / "nested.json"
    M.dump_json(nested, {"case_id": "c2", "output_contract": {
        "version": "1.0",
        "fields": {"manuscript": {"type": "string"}, "source_map": {"type": "array"},
                   "status": {"type": "string"}}}})
    out2 = tmp / "n.json"
    rc, _, err = run_cli(["init", "--case", nested, "--out", out2])
    assert rc == 0, (rc, err)
    r2 = M.load_json(out2)
    assert "manuscript" in r2 and "source_map" in r2 and "fields" not in r2, r2

    none_case = tmp / "none.json"
    M.dump_json(none_case, {"case_id": "c3"})
    out3 = tmp / "n3.json"
    rc, _, _ = run_cli(["init", "--case", none_case, "--out", out3])
    r3 = M.load_json(out3)
    assert rc == 0 and "methods_and_experiments" in r3 and "unanswered_parts" in r3, sorted(r3)


def t_init_prefill(tmp):
    """init --params 必须机械预填参数并保留来源，减少模型转录错误。"""
    params = tmp / "p4.json"
    run_cli(["extract", "--input-dir", tmp / "in", "--out", params])
    out = tmp / "draft_pre.json"
    rc, _, _ = run_cli(["init", "--case", tmp / "in" / "_case.json", "--params", params, "--out", out])
    assert rc == 0, f"rc={rc}"
    d = M.load_json(out)
    assert len(d["parameters"]) >= 5, len(d["parameters"])
    p = d["parameters"][0]
    assert p["source"]["file"] and p["source"]["locator"], p
    assert "预填" in d["status_reason"], d["status_reason"]


def t_salvage(tmp):
    """没有 draft（缺失或路径不存在）时，finalize 仍须写出可校验的部分结果。"""
    params = tmp / "p5.json"
    run_cli(["extract", "--input-dir", tmp / "in", "--out", params])
    for tag, extra in (("absent", []), ("missing_path", ["--draft", tmp / "nope.json"])):
        out = tmp / f"salvage_{tag}" / "result.json"
        rc, _, err = run_cli(["finalize", "--case", tmp / "in" / "_case.json",
                              "--params", params, "--input-dir", tmp / "in", "--out", out] + extra)
        assert rc == 0, (tag, rc, err)
        r = M.load_json(out)
        assert r["status"] == "partial" and r["overall"] == "fail", (tag, r["status"], r["overall"])
        assert len(r["parameters"]) >= 5 and r["parameters"][0]["source"]["file"], r["parameters"][:1]
        assert "draft.json" in r["status_reason"], r["status_reason"]
        assert len(r["unanswered_parts"]) >= 6, r["unanswered_parts"]
        assert (out.parent / "methods_and_experiments.md").is_file(), "兜底也必须写可编辑稿件"
        rc2, _, _ = run_cli(["validate", "--case", tmp / "in" / "_case.json", "--result", out])
        assert rc2 == 0, f"{tag} 兜底结果不满足契约"


def t_alias_contract(tmp):
    """契约用别名键（manuscript/params）时，必须回填而不是留空。"""
    casef = tmp / "alias_case.json"
    M.dump_json(casef, {"case_id": "c", "output_contract": {
        "manuscript": {"type": "string"}, "params": {"type": "array"}, "status": {"type": "string"}}})
    d = good_draft()
    draft = tmp / "alias_draft.json"
    M.dump_json(draft, d)
    out = tmp / "alias_out" / "result.json"
    rc, _, _ = run_cli(["finalize", "--case", casef, "--draft", draft,
                        "--input-dir", tmp / "in", "--out", out])
    assert rc == 0, f"rc={rc}"
    r = M.load_json(out)
    assert r["manuscript"] == d["methods_and_experiments"], f"manuscript 被留空（{len(r['manuscript'])} 字符）"
    assert len(r["params"]) == len(d["parameters"]), (len(r["params"]), len(d["parameters"]))
    rc2, _, _ = run_cli(["validate", "--case", casef, "--result", out])
    assert rc2 == 0, "别名契约结果应能通过 validate"


# ---------------------------------------------------------------- 主流程

def main():
    print(f"methods_tool {M.VERSION} 自测")
    tmp = Path(tempfile.mkdtemp(prefix="methods09_"))
    try:
        (tmp / "in").mkdir()
        build_fixture(tmp / "in")
        case("01 inspect 识别四类材料", lambda: t_inspect(tmp))
        case("02 extract 抽参并交叉确认", lambda: t_extract(tmp))
        case("03 extract 识别配置/日志漂移", lambda: t_extract_drift(tmp))
        case("04 合格草稿 13 维全过", lambda: t_good_draft(tmp))
        case("05 13 组对抗样例全部命中", lambda: t_mutants(tmp))
        case("06 finalize 无 --qa 不放行", lambda: t_fail_open(tmp))
        case("07 finalize 产出与契约校验", lambda: t_finalize(tmp))
        case("08 未知契约键按类型兜底", lambda: t_contract_coerce(tmp))
        case("09 refused 分支", lambda: t_refused(tmp))
        case("10 示例与实跑键集合一致", lambda: t_example_drift(tmp))
        case("11 空目录/畸形输入不崩", lambda: t_robust(tmp))
        case("12 控制文件不污染参数表", lambda: t_control_skipped(tmp))
        case("13 契约三种写法均可解析", lambda: t_contract_shapes(tmp))
        case("14 init 预填参数并保留来源", lambda: t_init_prefill(tmp))
        case("15 无 draft 兜底仍出结果", lambda: t_salvage(tmp))
        case("16 别名契约回填不丢内容", lambda: t_alias_contract(tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    total = len(PASS) + len(FAIL)
    print()
    if FAIL:
        print(f"FAILED {len(FAIL)}/{total}")
        for name, msg in FAIL:
            print(f"  - {name}: {msg}")
        return 1
    print(f"ALL {total} SUITES PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
