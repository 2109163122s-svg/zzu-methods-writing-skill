#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""写作09 方法与实验章节写作：抽取 - 对齐 - 校验 - 装配 - 契约验证。

零第三方依赖（仅标准库）。任何文件解析失败都降级为 warning，不中断流程。

子命令：
  inspect   扫描输入目录，输出材料清单与可抽取性概览
  extract   从配置/日志/代码/文档抽取参数与数据集，附来源定位
  init      按 output_contract 生成骨架（按类型兜底，不留 null）
  check     对草稿做 14 维确定性校验（--strict 时有 error 返回 1）
  finalize  装配 result.json + 可编辑稿件 + 参数表
  validate  校验契约完整性与内部一致性
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from pathlib import Path

VERSION = "1.1.0"
SCHEMA_RESULT = "weekly-skill.methods-writing/1"
SCHEMA_EXTRACT = "weekly-skill.methods-extract/1"
SCHEMA_QA = "weekly-skill.methods-qa/1"

CONFIG_EXT = {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".properties"}
LOG_EXT = {".log", ".out", ".err", ".jsonl", ".txt"}
CODE_EXT = {".py", ".r", ".sh", ".bash", ".zsh", ".m", ".jl"}
DOC_EXT = {".md", ".markdown", ".rst", ".csv", ".tsv"}
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".ipynb_checkpoints", ".venv", "venv"}
MAX_READ = 2 * 1024 * 1024

# 平台控制文件：case.json 是契约与预算，task.md 是题面，二者都不是实验材料。
# 若混进抽取，会把 min_chars / max_tokens / model_requests 当成实验参数写进正文。
CONTROL_FILES = {"case.json", "task.md"}

PRIORITY = {"config": 0, "code": 1, "log": 2, "doc": 3, "other": 4}

# 单位提示：键名后缀 -> 单位
UNIT_HINTS = [
    ("_ms", "ms"), ("_us", "us"), ("_ns", "ns"), ("_sec", "s"), ("_seconds", "s"),
    ("_minutes", "min"), ("_hours", "h"), ("_gb", "GB"), ("_mb", "MB"), ("_kb", "KB"),
    ("_tb", "TB"), ("_pct", "%"), ("_percent", "%"), ("_ratio", ""), ("_lr", ""),
]

MODEL_KEYS = {
    "lr", "learning_rate", "batch_size", "epochs", "epoch", "optimizer", "weight_decay",
    "momentum", "dropout", "warmup", "scheduler", "seed", "temperature", "top_p",
    "max_tokens", "context_length", "hidden_size", "num_layers", "num_heads",
    "image_size", "patch_size", "resolution", "threshold", "alpha", "beta", "eps",
    "patience", "fold", "folds", "cv", "stride", "window", "kernel", "stride_size",
}

STOP_KEYS = {
    "http", "https", "level", "info", "warning", "error", "debug", "time", "date",
    "file", "path", "pid", "host", "user", "msg", "message", "module", "line",
    "version_str", "url", "id", "index", "type", "status", "code",
}


# ---------------------------------------------------------------- 基础工具

def read_text(path: Path) -> str:
    raw = path.read_bytes()[:MAX_READ]
    for enc in ("utf-8-sig", "utf-16", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "ignore")


def load_json(path) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def dump_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def posix(p) -> str:
    return str(p).replace("\\", "/")


def num(v):
    """尽力把值解析成 float；失败返回 None。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        if not s:
            return None
        if s.endswith("%"):
            s = s[:-1]
        if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s):
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def sig(v) -> str:
    """数值签名：用于比较 1e-4 与 0.0001。"""
    f = num(v)
    if f is None:
        return str(v).strip().lower()
    return "%.10g" % f


def same_value(a, b) -> bool:
    fa, fb = num(a), num(b)
    if fa is not None and fb is not None:
        if fa == fb:
            return True
        scale = max(abs(fa), abs(fb), 1e-12)
        return abs(fa - fb) / scale < 1e-6
    return str(a).strip().lower() == str(b).strip().lower()


def classify(path: Path) -> str:
    ext = path.suffix.lower()
    name = path.name.lower()
    if name in (".env",) or ext in (".env",):
        return "config"
    if ext in CONFIG_EXT:
        # .txt 可能是日志，也可能是说明；按内容再判
        if ext == ".txt":
            head = read_text(path)[:400].lower()
            if "dataset" in head or "数据集" in head:
                return "doc"
            return "log"
        return "config"
    if ext in LOG_EXT:
        return "log"
    if ext in CODE_EXT:
        return "code"
    if ext in DOC_EXT:
        return "doc"
    if ext in (".pdf",):
        return "pdf"
    return "other"


# ---------------------------------------------------------------- 解析器（全部扁平化）

def flatten(obj, prefix="", out=None, depth=0):
    if out is None:
        out = {}
    if depth > 8:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, (dict, list)):
                flatten(v, key, out, depth + 1)
            else:
                out[key] = v
    elif isinstance(obj, list):
        scalars = [x for x in obj if not isinstance(x, (dict, list))]
        if len(scalars) == len(obj) and obj:
            out[prefix] = ", ".join(str(x) for x in obj)
        else:
            for i, v in enumerate(obj):
                flatten(v, f"{prefix}[{i}]", out, depth + 1)
    return out


def parse_yaml_subset(text: str) -> dict:
    """最小 YAML 子集：支持缩进嵌套、key: value、行内 [a, b]、列表项。"""
    out, stack = {}, [(0, "")]
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        line = raw.rstrip()
        indent = len(line) - len(line.lstrip(" "))
        body = line.strip()
        while stack and indent <= stack[-1][0] and len(stack) > 1:
            stack.pop()
        prefix = stack[-1][1]
        if body.startswith("- "):
            item = body[2:].strip()
            key = prefix
            arr = out.get(key)
            if not isinstance(arr, list):
                arr = []
                out[key] = arr
            arr.append(_scalar(item))
            continue
        if ":" not in body:
            continue
        key, _, val = body.partition(":")
        key = key.strip().strip("'\"")
        val = val.strip()
        full = f"{prefix}.{key}" if prefix else key
        if not val:
            stack.append((indent, full))
            out.setdefault(full, {})
        else:
            out[full] = _scalar(val)
    return {k: v for k, v in out.items() if not isinstance(v, dict)}


def _scalar(s: str):
    s = s.strip()
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_scalar(x.strip()) for x in inner.split(",")]
    low = s.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "none", "~"):
        return None
    n = num(s)
    if n is not None and re.fullmatch(r"[-+]?\d+(\.\d+)?([eE][-+]?\d+)?", s):
        return int(n) if re.fullmatch(r"[-+]?\d+", s) else n
    return s


def parse_toml_subset(text: str) -> dict:
    out, prefix = {}, ""
    for raw in text.splitlines():
        line = raw.split("#")[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            prefix = line[1:-1].strip().strip("[]")
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            key = f"{prefix}.{k.strip()}" if prefix else k.strip()
            out[key] = _scalar(v.strip())
    return out


def parse_ini_subset(text: str) -> dict:
    return parse_toml_subset(text)


def parse_env_subset(text: str) -> dict:
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = _scalar(v.strip())
    return out


KV_RE = re.compile(
    r"(?<![\w.\-])([A-Za-z_][\w.\-]{0,40})\s*[=:]\s*"
    r"(\"[^\"]{0,120}\"|'[^']{0,120}'|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?|[A-Za-z_][\w./\-]{0,60})"
)


def parse_log(text: str):
    """行式日志：先试 JSON Lines，再退回 key=value / key: value。"""
    found, lines = [], text.splitlines()
    for idx, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        if s.startswith("{") and s.endswith("}"):
            try:
                obj = json.loads(s)
                for k, v in flatten(obj).items():
                    if isinstance(v, (dict, list)):
                        continue
                    found.append((k, v, f"line:{idx}", s[:180]))
                continue
            except Exception:
                pass
        for m in KV_RE.finditer(s):
            k, v = m.group(1), _scalar(m.group(2))
            if k.lower() in STOP_KEYS:
                continue
            found.append((k, v, f"line:{idx}", s[:180]))
    return found


ARGPARSE_RE = re.compile(
    r"add_argument\(\s*[\"']--?([\w\-]+)[\"'](.{0,240}?)add_argument|"
    r"add_argument\(\s*[\"']--?([\w\-]+)[\"']([^)]{0,240})\)",
    re.S,
)
DEFAULT_RE = re.compile(r"default\s*=\s*([^,)]+)")
SEED_RES = [
    re.compile(r"manual_seed\(\s*(\d+)\s*\)"),
    re.compile(r"(?:np|numpy)\.random\.seed\(\s*(\d+)\s*\)"),
    re.compile(r"random\.seed\(\s*(\d+)\s*\)"),
    re.compile(r"set_seed\(\s*(\d+)\s*\)"),
    re.compile(r"^seed\s*[:=]\s*(\d+)", re.M),
]
CONST_RE = re.compile(r"^([A-Z][A-Z0-9_]{2,30})\s*=\s*(\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(?:#.*)?$", re.M)


SHELL_FLAG_RE = re.compile(r"--([A-Za-z][\w\-]{1,40})(?:[ =])\s*(\"[^\"]{0,80}\"|'[^']{0,80}'|[-\w./:+]+)")


def parse_code(text: str):
    found = []
    lines = text.splitlines()
    for m in SHELL_FLAG_RE.finditer(text):
        flag, val = m.group(1), _scalar(m.group(2))
        if isinstance(val, str) and val.startswith("-") and not num(val):
            continue
        if isinstance(val, str) and re.search(r"\.(ya?ml|json|toml|py|sh|txt|md|csv|pth|ckpt|log)$", val, re.I):
            continue
        if flag.lower() in ("config", "cfg", "input", "output", "out", "path", "file",
                            "dir", "workdir", "logdir", "ckpt", "resume", "save-dir", "data-root"):
            continue
        idx = text[: m.start()].count("\n") + 1
        found.append((flag.replace("-", "_"), val, f"line:{idx}",
                      lines[idx - 1][:160] if idx - 1 < len(lines) else ""))
    for m in ARGPARSE_RE.finditer(text):
        flag = m.group(1) or m.group(3)
        tail = m.group(2) or m.group(4) or ""
        dm = DEFAULT_RE.search(tail)
        if not flag or not dm:
            continue
        val = _scalar(dm.group(1).strip())
        if isinstance(val, (dict, list)) or val is None:
            continue
        idx = text[: m.start()].count("\n") + 1
        found.append((flag.replace("-", "_"), val, f"line:{idx}", lines[idx - 1][:160] if idx - 1 < len(lines) else ""))
    for r in SEED_RES:
        for m in r.finditer(text):
            idx = text[: m.start()].count("\n") + 1
            found.append(("seed", int(m.group(1)), f"line:{idx}",
                          lines[idx - 1][:160] if idx - 1 < len(lines) else ""))
            break
    for m in CONST_RE.finditer(text):
        idx = text[: m.start()].count("\n") + 1
        found.append((m.group(1).lower(), _scalar(m.group(2)), f"line:{idx}",
                      lines[idx - 1][:160] if idx - 1 < len(lines) else ""))
    return found


def parse_md_tables(text: str):
    """识别含 参数/param/数据集/dataset 表头的 markdown 表。"""
    rows, cur, hdr = [], [], None
    for line in text.splitlines() + [""]:
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if hdr is None:
                hdr = cells
            elif set("".join(cells)) <= set("-: "):
                continue
            else:
                cur.append(cells)
        else:
            if hdr and cur:
                rows.append((hdr, cur))
            hdr, cur = None, []
    return rows


# ---------------------------------------------------------------- 抽取

def guess_unit(name: str, raw) -> str:
    low = name.lower()
    if isinstance(raw, str) and raw.strip().endswith("%"):
        return "%"
    for suffix, unit in UNIT_HINTS:
        if low.endswith(suffix):
            return unit
    return ""


def guess_target(key: str) -> str:
    parts = key.split(".")
    return ".".join(parts[:-1]) if len(parts) > 1 else ""


def extract_from_file(path: Path, rel: str):
    """返回 (entries, warnings)。entry = dict(name,value,unit,target,source,kind)"""
    kind = classify(path)
    out, warns = [], []
    if kind in ("pdf", "other"):
        if kind == "pdf":
            warns.append({"code": "pdf_not_parsed", "file": rel,
                          "detail": "PDF 未做文本抽取，参数需人工从文本层核对"})
        return out, warns
    try:
        text = read_text(path)
    except Exception as exc:
        warns.append({"code": "file_unreadable", "file": rel, "detail": str(exc)[:120]})
        return out, warns

    flat = {}
    try:
        if path.suffix.lower() == ".json":
            flat = flatten(json.loads(text))
        elif path.suffix.lower() in (".yaml", ".yml"):
            flat = parse_yaml_subset(text)
        elif path.suffix.lower() == ".toml":
            flat = parse_toml_subset(text)
        elif path.suffix.lower() in (".ini", ".cfg", ".conf"):
            flat = parse_ini_subset(text)
        elif path.suffix.lower() in (".env", ".properties") or path.name == ".env":
            flat = parse_env_subset(text)
    except Exception as exc:
        warns.append({"code": "parse_degraded", "file": rel, "detail": str(exc)[:120]})

    line_map = {}
    tokens = {}
    if kind == "config":
        for ln in text.splitlines():
            m = re.match(r"\s*[\"']?([\w.\-]+)[\"']?\s*[:=]\s*(.+?)\s*(?:#.*)?$", ln)
            if not m:
                continue
            leaf_name = m.group(1)
            tok = m.group(2).strip().strip("'\"")
            tokens.setdefault(leaf_name, []).append((ln.strip()[:160], tok))
            line_map.setdefault(leaf_name, ln.strip()[:160])

    for key, val in flat.items():
        if isinstance(val, (dict, list)) or val is None or val == "":
            continue
        leaf = key.split(".")[-1].split("[")[0]
        if leaf.lower() in STOP_KEYS:
            continue
        if isinstance(val, bool):
            pass
        elif num(val) is None and not isinstance(val, str):
            continue
        if isinstance(val, str) and len(val) > 80:
            continue
        # 路径型取值（--config / --output 等）不是实验参数
        if isinstance(val, str) and re.search(r"\.(ya?ml|json|toml|py|sh|txt|md|csv|pth|ckpt|log)$", val, re.I):
            continue
        if leaf.lower() in ("config", "cfg", "input", "output", "out", "path", "file", "dir",
                            "workdir", "logdir", "ckpt", "resume", "save_dir", "data_root"):
            continue
        # 保留原始写法（3.0e-4 不被归一成 0.0003），并按取值消歧引文行
        quote, tok = line_map.get(leaf), None
        for line, t in tokens.get(leaf, []):
            if same_value(t, val):
                quote, tok = line, t
                break
        out_val = tok if (tok is not None and isinstance(val, (int, float))
                          and not isinstance(val, bool)) else val
        out.append({
            "name": leaf, "key": key, "value": out_val,
            "unit": guess_unit(leaf, out_val), "target": guess_target(key),
            "source": {"file": rel, "locator": f"key:{key}",
                       "quote": quote or _quote_for(flat, key, val)},
            "kind": "config",
        })

    if kind == "log":
        seen = set()
        for k, v, loc, quote in parse_log(text):
            leaf = k.split(".")[-1]
            if leaf.lower() in MODEL_KEYS or num(v) is not None or leaf.lower() in ("seed", "optimizer", "dataset", "version"):
                if (leaf, sig(v)) in seen:
                    continue
                seen.add((leaf, sig(v)))
                out.append({"name": leaf, "key": k, "value": v, "unit": guess_unit(leaf, v),
                            "target": "", "source": {"file": rel, "locator": loc, "quote": quote},
                            "kind": "log"})
    elif kind == "code":
        seen = set()
        for k, v, loc, quote in parse_code(text):
            if (k, sig(v)) in seen:
                continue
            seen.add((k, sig(v)))
            out.append({"name": k, "key": k, "value": v, "unit": guess_unit(k, v),
                        "target": "", "source": {"file": rel, "locator": loc, "quote": quote},
                        "kind": "code"})
    elif kind == "doc":
        for hdr, rows in parse_md_tables(text):
            h = " ".join(hdr).lower()
            if not any(t in h for t in ("参数", "param", "name", "名称")):
                continue
            idx = {c.lower(): i for i, c in enumerate(hdr)}
            for r in rows:
                if len(r) < 2:
                    continue
                name = r[0].strip("`* ")
                raw = r[1].strip("`* ")
                if not name or not raw:
                    continue
                out.append({"name": re.sub(r"[\s\-]+", "_", name).lower(), "key": name, "value": _scalar(raw),
                            "unit": guess_unit(name, raw), "target": "",
                            "source": {"file": rel, "locator": "quote:" + _short(raw), "quote": _short(raw)},
                            "kind": "doc"})
    return out, warns


def _short(s, n=120):
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s[:n]


def _quote_for(flat, key, val):
    """配置文件中该键所在行的原文片段（用于逐字核对）。"""
    return f"{key.split('.')[-1]}: {val}"


STATIC_KEYS = {
    "batch_size", "seed", "epochs", "image_size", "num_classes", "optimizer",
    "weight_decay", "dropout", "warmup_epochs", "max_tokens", "context_length",
    "num_layers", "num_heads", "patch_size", "temperature", "threshold", "folds",
}

# 日志里的观测指标：属于"结果"，不进参数表
METRIC_NAMES = {
    "loss", "train_loss", "val_loss", "test_loss", "acc", "accuracy", "test_acc", "val_acc",
    "top1", "top5", "f1", "macro_f1", "auc", "auroc", "precision", "recall", "bleu", "rouge",
    "meteor", "latency", "latency_ms", "throughput", "fps", "step", "epoch", "iter",
    "iteration", "perplexity", "psnr", "ssim", "mae", "rmse", "mse", "r2", "score",
}


def _uniq(vals):
    out = []
    for v in vals:
        if sig(v) not in [sig(x) for x in out]:
            out.append(v)
    return out


def _obs_payload(e, declared=None):
    return {
        "file": e["source"]["file"], "locator": e["source"]["locator"],
        "quote": e["source"]["quote"], "value": e["value"], "kind": e["kind"],
        "matches_declared": None if declared is None else same_value(e["value"], declared),
    }


def merge_entries(entries):
    """declared(config) 为主，code/log 作为 observed 附加；只有 config 之间不一致才算冲突。

    日志里的 lr/loss/step 会随训练进程变化，属序列值，不作冲突判定；
    但 batch_size/seed 这类静态键若与配置不一致，记入 static_drift 供告警。
    """
    by_name = {}
    for e in entries:
        by_name.setdefault(e["name"].lower(), []).append(e)

    merged = []
    for name, lst in by_name.items():
        declared = [e for e in lst if e["kind"] == "config"]
        observed = [e for e in lst if e["kind"] in ("code", "log")]
        docs = [e for e in lst if e["kind"] == "doc"]

        if declared:
            groups = {}
            for e in declared:
                groups.setdefault(e.get("target") or "", []).append(e)
            multi = len(groups) > 1
            for target, group in groups.items():
                vals = _uniq([e["value"] for e in group])
                attached = [] if multi else observed
                payload = [_obs_payload(o, group[0]["value"]) for o in attached]
                confirmed = [f'{o["file"]}#{o["locator"]}' for o in payload if o["matches_declared"]]
                drift = []
                if name in STATIC_KEYS:
                    drift = [o["value"] for o in payload
                             if o["matches_declared"] is False and num(o["value"]) is not None]
                unit = next((e.get("unit") for e in group if e.get("unit")), "")
                merged.append({
                    "name": group[0]["name"], "value": group[0]["value"], "unit": unit,
                    "target": target, "kind": "config",
                    "sources": [dict(e["source"], value=e["value"], kind=e["kind"]) for e in group],
                    "observed": payload,
                    "confirmed_by": confirmed,
                    "static_drift": drift,
                    "candidates": vals,
                    "conflict": len(vals) > 1,
                })
            if multi:
                for e in observed:
                    merged.append({
                        "name": e["name"], "value": e["value"], "unit": e.get("unit", ""),
                        "target": "", "kind": e["kind"],
                        "sources": [dict(e["source"], value=e["value"], kind=e["kind"])],
                        "observed": [], "confirmed_by": [], "static_drift": [],
                        "candidates": [e["value"]], "conflict": False,
                    })
        elif observed:
            first = observed[0]
            merged.append({
                "name": first["name"], "value": first["value"], "unit": first.get("unit", ""),
                "target": "", "kind": first["kind"],
                "sources": [dict(e["source"], value=e["value"], kind=e["kind"]) for e in observed],
                "observed": [_obs_payload(e) for e in observed],
                "confirmed_by": [], "static_drift": [],
                "candidates": _uniq([e["value"] for e in observed]),
                "conflict": False,
            })
        else:
            first = docs[0]
            merged.append({
                "name": first["name"], "value": first["value"], "unit": first.get("unit", ""),
                "target": "", "kind": "doc",
                "sources": [dict(e["source"], value=e["value"], kind=e["kind"]) for e in docs],
                "observed": [], "confirmed_by": [], "static_drift": [],
                "candidates": _uniq([e["value"] for e in docs]), "conflict": False,
            })
    merged.sort(key=lambda x: (x["name"].lower(), x["target"]))
    return merged


def cmd_extract(args):
    root = Path(args.input_dir)
    doc = extract_doc(root)
    dump_json(args.out, doc)
    print(json.dumps({"out": posix(args.out), "parameters": len(doc["parameters"]),
                      "metrics": len(doc["metrics_observed"]),
                      "conflicts": doc["summary"]["conflicts"],
                      "warnings": len(doc["warnings"])}, ensure_ascii=False))
    return 0


def extract_doc(root: Path):
    """扫描材料并抽参。case.json / task.md 只登记为 control，不参与抽取。"""
    files = list(walk_files(root))
    entries, warns, inventory = [], [], []
    for p, rel in files:
        kind = "control" if is_control(p, root) else classify(p)
        inventory.append({"path": rel, "kind": kind, "bytes": p.stat().st_size})
        if kind in ("pdf", "other", "control"):
            if kind == "pdf":
                warns.append({"code": "pdf_not_parsed", "file": rel,
                              "detail": "PDF 未抽取文本，参数请人工核对后写入 parameters[].source"})
            continue
        es, ws = extract_from_file(p, rel)
        entries.extend(es)
        warns.extend(ws)
    merged = merge_entries(entries)
    def _is_metric(name):
        low = name.lower()
        if low in METRIC_NAMES:
            return True
        for pre in ("train_", "val_", "test_", "eval_", "valid_"):
            if low.startswith(pre) and low[len(pre):] in METRIC_NAMES:
                return True
        return False

    metrics = [m for m in merged if m["kind"] == "log" and _is_metric(m["name"])]
    params = [m for m in merged if not (m["kind"] == "log" and _is_metric(m["name"]))]
    conflicts = [m for m in params if m["conflict"]]
    by_kind = {k: sum(1 for m in params if m["kind"] == k) for k in ("config", "code", "log", "doc")}
    by_kind["control"] = sum(1 for f in inventory if f["kind"] == "control")
    return {
        "schema": SCHEMA_EXTRACT,
        "version": VERSION,
        "input_dir": posix(root),
        "files": inventory,
        "parameters": params,
        "metrics_observed": metrics,
        "summary": {
            "files_scanned": len(inventory),
            "parameters_found": len(params),
            "metrics_observed": len(metrics),
            "with_locator": sum(1 for m in params if m["sources"]),
            "confirmed_by_log_or_code": sum(1 for m in params if m.get("confirmed_by")),
            "conflicts": len(conflicts),
            "static_drift": sum(1 for m in params if m.get("static_drift")),
            "by_kind": by_kind,
        },
        "warnings": warns,
    }


def is_control(p: Path, root: Path) -> bool:
    if p.name.lower() not in CONTROL_FILES:
        return False
    try:
        return p.parent.resolve() == Path(root).resolve()
    except OSError:
        return p.parent == root


def walk_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            try:
                rel = posix(p.relative_to(root))
            except ValueError:
                rel = posix(p)
            yield p, rel


def cmd_inspect(args):
    root = Path(args.input_dir)
    inv, by_kind = [], {}
    for p, rel in walk_files(root):
        kind = "control" if is_control(p, root) else classify(p)
        size = p.stat().st_size
        inv.append({"path": rel, "kind": kind, "bytes": size})
        by_kind[kind] = by_kind.get(kind, 0) + 1
    brief = {
        "schema": "weekly-skill.methods-inspect/1",
        "input_dir": posix(root),
        "files": inv,
        "by_kind": by_kind,
        "readiness": {
            "has_config": by_kind.get("config", 0) > 0,
            "has_log": by_kind.get("log", 0) > 0,
            "has_code": by_kind.get("code", 0) > 0,
            "has_doc": by_kind.get("doc", 0) > 0,
            "has_pdf": by_kind.get("pdf", 0) > 0,
        },
        "note": "config/code/log 可自动抽取参数并给出行号或键路径定位；PDF 仅登记，需人工核对文本层。",
    }
    dump_json(args.out, brief)
    print(json.dumps({"out": posix(args.out), "files": len(inv), "by_kind": by_kind}, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- 契约

ALIASES = {
    "methods_section": "methods_and_experiments",
    "manuscript": "methods_and_experiments",
    "section_text": "methods_and_experiments",
    "methods": "methods_and_experiments",
    "main_result": "methods_and_experiments",
    "deliverable": "methods_and_experiments",
    "section": "methods_and_experiments",
    "method_steps": "steps",
    "step_list": "steps",
    "procedure": "steps",
    "protocol": "steps",
    "setup": "experimental_setup",
    "experimental_settings": "experimental_setup",
    "data": "datasets",
    "dataset": "datasets",
    "data_sets": "datasets",
    "baseline": "baselines",
    "baseline_comparison": "baselines",
    "controls": "baselines",
    "reproducibility_checklist": "reproducibility",
    "repro": "reproducibility",
    "reproduction": "reproducibility",
    "constraints": "limitations",
    "known_limitations": "limitations",
    "limitations_and_scope": "limitations",
    "params": "parameters",
    "parameter_table": "parameters",
    "open_questions": "unanswered_parts",
    "unanswered": "unanswered_parts",
    "gaps": "unanswered_parts",
    "change_log": "changes",
    "diff": "changes",
    "sources": "evidence",
    "source_map": "evidence",
    "provenance": "evidence",
    "uncertainties": "uncertainty",
    "citations": "references",
    "refs": "references",
}

DEFAULTS = {"string": "", "array": [], "object": {}, "number": 0.0, "integer": 0, "boolean": False}


def coerce_by_type(value, typ):
    t = (typ or "").lower()
    if t in ("array", "list"):
        if isinstance(value, list):
            return value
        if value in (None, ""):
            return []
        return [value]
    if t in ("object", "dict", "map"):
        if isinstance(value, dict):
            return value
        return {} if value is None else {}
    if t in ("number", "float"):
        f = num(value)
        return f if f is not None else 0.0
    if t in ("integer", "int"):
        f = num(value)
        return int(f) if f is not None else 0
    if t in ("boolean", "bool"):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("true", "yes", "1")
        return False
    if t == "string":
        if value is None:
            return ""
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return value if value is not None else DEFAULTS["string"]


FIELD_WRAPPERS = ("fields", "properties", "outputs", "result_fields", "schema")
SCHEMA_META = {"type", "$schema", "title", "description", "required", "additionalproperties"}
WRAPPER_META = {"version", "name", "schema_version", "id"}
DEFAULT_CONTRACT = {
    "case_id": "string", "status": "string", "case_status": "string",
    "overall": "string", "status_reason": "string",
    "methods_and_experiments": "string", "steps": "array", "parameters": "array",
    "datasets": "array", "baselines": "array", "experimental_setup": "object",
    "reproducibility": "object", "limitations": "array", "evidence": "array",
    "unanswered_parts": "array", "uncertainty": "array", "changes": "array",
    "artifacts": "array", "verification": "object", "notes": "string",
}


def _spec_type(spec) -> str:
    if isinstance(spec, str):
        return spec
    if not isinstance(spec, dict):
        return "string"
    t = spec.get("type") or spec.get("dtype")
    if isinstance(t, str):
        return t
    if isinstance(t, list):  # JSON Schema 的 ["string", "null"] 之类
        t = next((x for x in t if isinstance(x, str) and x != "null"), "string")
        return t
    if isinstance(spec.get("properties"), dict):
        return "object"
    if isinstance(spec.get("items"), dict):
        return "array"
    return "string"


def _field_map_from(obj):
    """把 dict / list 形态的契约归一成 {字段名: 类型}；不像字段表返回 None。"""
    if isinstance(obj, dict):
        items = [(k, v) for k, v in obj.items() if str(k).lower() not in SCHEMA_META]

        def looks(v):
            if isinstance(v, str):
                return True
            if isinstance(v, dict):
                return any(x in v for x in ("type", "dtype", "description", "items", "properties")) or not v
            return False

        if items and all(looks(v) for _, v in items):
            return {str(k): _spec_type(v) for k, v in items}
        return None
    if isinstance(obj, list):
        out = {}
        for it in obj:
            if isinstance(it, str):
                out[it] = "string"
            elif isinstance(it, dict):
                k = it.get("name") or it.get("key") or it.get("field") or it.get("id")
                if isinstance(k, str) and k.strip():
                    out[k.strip()] = _spec_type(it)
        return out or None
    return None


def contract_fields(case) -> dict:
    """兼容 dict / list / 嵌套 fields·properties 三种契约写法；缺失时退回标准 20 键。"""
    oc = case.get("output_contract")
    if oc is None:
        oc = case.get("outputContract")
    if oc is None:
        oc = case.get("contract")
    if isinstance(oc, dict):
        wrappers = [w for w in FIELD_WRAPPERS if w in oc]
        if len(wrappers) == 1:
            others = {str(k).lower() for k in oc if k != wrappers[0]}
            inner = oc[wrappers[0]]
            if others <= (SCHEMA_META | WRAPPER_META) and isinstance(inner, (dict, list)):
                fields = _field_map_from(inner)
                if fields:
                    return fields
    fields = _field_map_from(oc)
    if fields:
        return fields
    return dict(DEFAULT_CONTRACT)


def base_skeleton(case) -> dict:
    res = {}
    for k, typ in contract_fields(case).items():
        res[k] = coerce_by_type(None, typ)
    return res


def params_to_draft_params(params_doc, limit=60):
    """把 extract 的 parameters[] 机械转换成草稿的 parameters[]（保留第一条来源）。"""
    out = []
    for m in (params_doc or {}).get("parameters") or []:
        if not isinstance(m, dict):
            continue
        name = str(m.get("name") or "").strip()
        if not name:
            continue
        srcs = [s for s in (m.get("sources") or []) if isinstance(s, dict) and s.get("file")]
        s = srcs[0] if srcs else {}
        out.append({
            "name": name,
            "value": m.get("value"),
            "unit": m.get("unit") or "",
            "target": m.get("target") or "",
            "source": {"file": s.get("file", ""), "locator": s.get("locator", ""),
                       "quote": s.get("quote", "")},
        })
        if len(out) >= limit:
            break
    return out


def params_to_uncertainty(params_doc):
    out = []
    for m in (params_doc or {}).get("parameters") or []:
        if not isinstance(m, dict):
            continue
        if m.get("conflict"):
            out.append({"item": m.get("name"), "detail": "材料间取值不一致：%s" % (m.get("candidates"),),
                        "handling": "以主配置为准，正文注明全部候选值"})
        if m.get("static_drift"):
            out.append({"item": m.get("name"), "detail": "配置声明 %s，日志/代码实测 %s" %
                        (m.get("value"), m.get("static_drift")),
                        "handling": "正文按声明值撰写并注明实测值"})
    return out


def salvage_draft(params_doc, case):
    """没有 draft.json 时的兜底：只落可定位的参数表与缺口清单，不编正文。"""
    prose = (
        "## 方法与实验（未完成稿）\n\n"
        "本节由 `finalize` 兜底路径生成：未收到 `draft.json`，因此只把材料中可定位的参数整理成表，"
        "正文尚未撰写。以下各项均需作者确认后才能作为事实引用：\n\n"
        "- 实验步骤与判断条件：[待确认]\n"
        "- 数据集版本与划分：[待确认]\n"
        "- 对照对象、版本与预算：[待确认]\n"
        "- 硬件/软件环境与重复次数：[待确认]\n"
        "- 复现命令与随机种子：[待确认]\n"
        "- 限制条件与具体失效场景：[待确认]\n"
    )
    gaps = [
        {"item": "steps", "why": "无 draft.json，无法从材料自动推断有序步骤"},
        {"item": "datasets", "why": "无 draft.json，数据集版本与划分未确认"},
        {"item": "baselines", "why": "无 draft.json，对照对象与预算未确认"},
        {"item": "experimental_setup", "why": "无 draft.json，环境与重复次数未确认"},
        {"item": "reproducibility", "why": "无 draft.json，复现命令与种子未确认"},
        {"item": "limitations", "why": "无 draft.json，限制条件未撰写"},
    ]
    res = base_skeleton(case)
    res.update({
        "case_id": case.get("case_id") or case.get("id") or "",
        "status": "partial", "case_status": "incomplete", "overall": "n/a",
        "status_reason": "未收到 draft.json：已落参数表与缺口清单，正文待补。",
        "methods_and_experiments": prose,
        "steps": [], "parameters": params_to_draft_params(params_doc),
        "datasets": [], "baselines": [], "experimental_setup": {}, "reproducibility": {},
        "limitations": [], "evidence": [], "unanswered_parts": gaps,
        "uncertainty": params_to_uncertainty(params_doc), "changes": [],
        "artifacts": [], "verification": {"checks": [], "summary": "salvage"},
        "notes": "finalize 兜底：无 draft.json，仅落参数表与缺口清单，不得当作完稿。",
    })
    return res


def cmd_init(args):
    case = load_json(args.case)
    res = base_skeleton(case)
    res.update({
        "case_id": case.get("case_id") or case.get("id") or "",
        "status": "partial",
        "case_status": "incomplete",
        "overall": "n/a",
        "status_reason": "骨架已落盘，等待参数抽取与章节撰写。",
        "methods_and_experiments": "",
        "steps": [], "parameters": [], "datasets": [], "baselines": [],
        "experimental_setup": {}, "reproducibility": {}, "limitations": [],
        "evidence": [], "unanswered_parts": [], "uncertainty": [], "changes": [],
        "artifacts": [], "verification": {"checks": [], "summary": "pending"},
    })
    if args.params and Path(args.params).is_file():
        pd = load_json(args.params)
        res["parameters"] = params_to_draft_params(pd)
        res["uncertainty"] = params_to_uncertainty(pd)
        res["status_reason"] = ("骨架已落盘，并从 params.json 预填 %d 条参数；"
                                "正文与其余五要素待写。" % len(res["parameters"]))
    dump_json(args.out, res)
    print(json.dumps({"out": posix(args.out), "contract_keys": len(contract_fields(case)),
                      "parameters": len(res["parameters"])}, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- 校验

MARKER_RE = re.compile(r"\[(待确认|待核实|需作者确认|材料未提供|待补|未提供)\]|（待确认）")
PLACEHOLDER_RE = re.compile(r"\b(TODO|TBD|FIXME|XXX|PLACEHOLDER)\b|待填|待补充|\?\?\?")
VERSION_RE = re.compile(r"\b\d+\.\d+\.\d+\b")
NUM_TOKEN = re.compile(
    r"(?<![\w.])([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(%|‰)?"
    r"(?:\s*(GB|MB|KB|TB|ms|us|µs|ns|min|h|s|epochs?|steps?|samples?|images?|例|张|次))?"
)
UNIT_WORDS = {"GB", "MB", "KB", "TB", "ms", "us", "µs", "ns", "min", "h", "s",
              "epochs", "epoch", "steps", "step", "samples", "sample", "images", "image", "例", "张", "次"}
SCENARIO_RE = re.compile(r"(当|在.{0,14}(时|情况下)|若|一旦|超过|低于|高于|不足|跨|分布外|OOD|规模|样本量|长尾|小样本)")
FAILURE_RE = re.compile(r"(失效|退化|不适用|无法|下降|失败|偏差|有偏|偏大|偏小|不可靠|不稳|局限|误判|漏检|不可直接比较|不可比)")
GENERIC_LIMIT = re.compile(r"^(受限于?(实验)?条件|时间有限|资源有限|未来工作|有待进一步研究)[。.]?$")


# 中文正文里的常见参数说法（用于"正文数值 vs 参数表"对齐）
CN_ALIASES = {
    "batch_size": ["批大小", "批量大小", "批尺寸", "batch size"],
    "lr": ["学习率", "初始学习率", "learning rate"],
    "weight_decay": ["权重衰减", "正则化系数", "weight decay"],
    "epochs": ["训练轮数", "总轮数", "epoch 数"],
    "warmup_epochs": ["预热轮数", "预热阶段"],
    "seed": ["随机种子", "种子值"],
    "dropout": ["丢弃率", "dropout 率"],
    "image_size": ["输入分辨率", "输入尺寸", "图像尺寸"],
    "num_classes": ["类别数", "分类数"],
    "optimizer": ["优化器"],
    "temperature": ["温度系数"],
    "threshold": ["判定阈值", "置信度阈值"],
    "folds": ["折数", "交叉验证折数"],
    "max_tokens": ["最大生成长度", "最大长度"],
}


def prose_of(draft) -> str:
    v = draft.get("methods_and_experiments")
    return v if isinstance(v, str) else ""


def collect_draft_numbers(draft, input_dir=None) -> set:
    """收集除正文以外的全部数值（含输入材料中的原始数值，避免正常引用被误报为未溯源）。"""
    allowed = set()

    def add_str(s: str):
        for v in VERSION_RE.findall(s):
            allowed.add(sig(v))
        for m in re.finditer(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s.replace(",", "")):
            tok = m.group(0)
            allowed.add(sig(tok))
            allowed.add(sig(tok.lstrip("+-")))

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("methods_and_experiments", "status_reason", "notes"):
                    continue
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, (int, float)) and not isinstance(o, bool):
            allowed.add(sig(o))
        elif isinstance(o, str):
            add_str(o)

    walk(draft)
    if input_dir and Path(input_dir).is_dir():
        for p, r in walk_files(Path(input_dir)):
            if Path(r).name.lower() in ("case.json", "_case.json", "task.md", "_draft.json", "draft.json", "qa.json", "params.json"):
                continue
            if p.suffix.lower() in (".md", ".txt", ".yaml", ".yml", ".json", ".py", ".sh", ".csv", ".toml", ".ini", ".cfg", ".log"):
                try:
                    add_str(read_text(p))
                except Exception:  # noqa: BLE001
                    pass
    return allowed


def _precise(tok: str, unit: str) -> bool:
    if "." in tok or "e" in tok.lower():
        return True
    if unit:
        return True
    f = num(tok)
    return f is not None and abs(f) >= 1000


def find_file(input_dir: Path, rel: str):
    if not rel:
        return None
    rel = rel.replace("\\", "/").lstrip("./")
    direct = input_dir / rel
    if direct.is_file():
        return direct
    name = Path(rel).name
    cands = [p for p, r in walk_files(input_dir) if Path(r).name == name]
    if len(cands) == 1:
        return cands[0]
    cands = [p for p, r in walk_files(input_dir) if r.endswith(rel)]
    return cands[0] if cands else None


def resolve_source(src, input_dir):
    """返回 (ok, code, detail)。"""
    if not isinstance(src, dict):
        return False, "param_source_missing", "source 不是对象"
    rel = src.get("file") or ""
    loc = (src.get("locator") or "").strip()
    quote = (src.get("quote") or "").strip()
    if not rel:
        return False, "param_source_missing", "未给出 source.file"
    path = find_file(input_dir, rel) if input_dir else None
    if path is None:
        return False, "param_source_unresolved", f"输入中找不到文件 {rel}"
    text = read_text(path)
    norm_text = re.sub(r"\s+", " ", text)
    if loc.startswith("key:"):
        key = loc[4:].strip()
        try:
            if path.suffix.lower() == ".json":
                flat = flatten(json.loads(text))
            elif path.suffix.lower() in (".yaml", ".yml"):
                flat = parse_yaml_subset(text)
            elif path.suffix.lower() in (".toml", ".ini", ".cfg", ".conf"):
                flat = parse_toml_subset(text)
            else:
                flat = parse_env_subset(text)
        except Exception as exc:
            return False, "param_source_unresolved", f"{rel} 解析失败：{str(exc)[:60]}"
        if key not in flat:
            leaf = key.split(".")[-1]
            hits = [k for k in flat if k.split(".")[-1].split("[")[0] == leaf]
            if len(hits) == 1:
                key = hits[0]
            else:
                return False, "param_source_unresolved", f"{rel} 中不存在键 {key}"
        return True, "", f"{rel}#{key}={flat[key]}"
    if loc.startswith("line:"):
        spec = loc[5:]
        try:
            if "-" in spec:
                a, b = spec.split("-", 1)
                start, end = int(a), int(b)
            else:
                start = end = int(spec)
        except ValueError:
            return False, "param_source_unresolved", f"行号无法解析：{loc}"
        lines = text.splitlines()
        if start < 1 or start > len(lines):
            return False, "param_source_unresolved", f"{rel} 只有 {len(lines)} 行，定位 {loc} 越界"
        seg = "\n".join(lines[start - 1:min(end, len(lines))])
        if quote and re.sub(r"\s+", " ", quote) not in re.sub(r"\s+", " ", seg):
            return False, "evidence_not_verbatim", f"引文在 {rel}:{start} 处找不到：{quote[:60]}"
        return True, "", f"{rel}#L{start}"
    if loc.startswith("quote:") or (quote and not loc):
        q = quote or loc[6:]
        if re.sub(r"\s+", " ", q) not in norm_text:
            return False, "evidence_not_verbatim", f"引文在 {rel} 中找不到：{q[:60]}"
        return True, "", f"{rel}#quote"
    if quote:
        if re.sub(r"\s+", " ", quote) not in norm_text:
            return False, "evidence_not_verbatim", f"引文在 {rel} 中找不到：{quote[:60]}"
        return True, "", f"{rel}#quote"
    if loc:
        return True, "", f"{rel}#{loc}"
    return False, "param_source_missing", f"定位符不可识别：{loc or '(空)'}"


def run_checks(draft, case=None, input_dir=None, artifacts_dir=None, params_doc=None):
    errs, warns = [], []

    def E(code, detail, **kw):
        errs.append({"code": code, "detail": detail, **kw})

    def W(code, detail, **kw):
        warns.append({"code": code, "detail": detail, **kw})

    prose = prose_of(draft)
    steps = draft.get("steps") or []
    params = draft.get("parameters") or []
    datasets = draft.get("datasets") or []
    baselines = draft.get("baselines") or []
    repro = draft.get("reproducibility") or {}
    limits = draft.get("limitations") or []
    setup = draft.get("experimental_setup") or {}
    gaps = draft.get("unanswered_parts") or []
    evidence = draft.get("evidence") or []

    # 1. 六要素
    elements = {
        "steps": len([s for s in steps if isinstance(s, dict) and (s.get("action") or s.get("step"))]) >= 3,
        "experimental_setup": bool(setup) and any(setup.values()),
        "parameters": len(params) >= 1,
        "datasets": len(datasets) >= 1,
        "baselines": len(baselines) >= 1,
        "reproducibility": bool(repro) and any(repro.values()),
        "limitations": len(limits) >= 1,
    }
    declared = " ".join(str(g.get("item", "")) for g in gaps if isinstance(g, dict))
    has_core = bool(params or steps or datasets) and len(prose) >= 120
    for name, ok in elements.items():
        if ok:
            continue
        if name in declared or any(name in str(g) for g in gaps) or has_core:
            W("element_gap_declared", f"{name} 缺失或未填（已保留提示）")
        else:
            E("missing_element", f"六要素缺少 {name}，且正文/核心要素不足")
    if len(prose) < 120:
        E("missing_element", f"正文过短（{len(prose)} 字符），不足以构成方法与实验章节")

    # 2. 正文数字可溯源
    allowed = collect_draft_numbers(draft, input_dir)
    body = re.sub(r"^#{1,6}.*$", " ", prose, flags=re.M)
    body = VERSION_RE.sub(" ", body)
    body = re.sub(r"\bp\s*[<>=]\s*0\.\d+", " ", body, flags=re.I)  # 显著性阈值属报告惯例
    untraced = []
    for m in NUM_TOKEN.finditer(body):
        tok, pct, unit = m.group(1), m.group(2), m.group(3)
        if unit and unit.lower() not in {u.lower() for u in UNIT_WORDS}:
            continue
        if not _precise(tok, unit or pct or ""):
            continue
        if sig(tok) in allowed:
            continue
        untraced.append(m.group(0).strip())
    for t in sorted(set(untraced))[:12]:
        E("number_not_traceable", f"正文数值 {t!r} 在参数表/数据集/证据中找不到来源")

    # 3. 正文与参数表对齐
    # 与文件名/字段名同形的键（train/val/test/name/version…）不做正文对齐，避免 train.py 之类误触发
    GENERIC_PROSE_NAMES = {"train", "val", "test", "dev", "valid", "eval", "name", "version",
                           "size", "score", "type", "path", "file", "id", "index", "split"}
    table = {}
    for p in params:
        if not isinstance(p, dict):
            continue
        nm = str(p.get("name") or "").strip().lower()
        if nm in GENERIC_PROSE_NAMES:
            continue
        if len(nm) < 3 and nm not in CN_ALIASES:
            continue
        variants = {nm, nm.replace("_", " ").replace("-", " ")}
        variants |= set(CN_ALIASES.get(nm, []))
        for alias in variants:
            if alias:
                table[alias] = p.get("value")
    for alias, val in table.items():
        if not alias:
            continue
        if re.fullmatch(r"[a-z0-9_\- ]+", alias):
            pat = re.compile(r"(?<![a-z0-9_])" + re.escape(alias) + r"(?![a-z0-9_])")
        else:
            pat = re.compile(re.escape(alias))
        m = pat.search(body.lower())
        if not m:
            continue
        window = body[m.end(): m.end() + 28].split("\n")[0]
        nums = [x.group(1) for x in NUM_TOKEN.finditer(window)]
        if not nums:
            continue
        if not any(same_value(n, val) for n in nums[:2]):
            E("prose_param_mismatch",
              f"正文 {alias} 附近写作 {nums[0]}，参数表为 {val}")

    # 4. 参数来源
    for i, p in enumerate(params):
        if not isinstance(p, dict):
            E("param_source_missing", f"parameters[{i}] 不是对象")
            continue
        if not str(p.get("name") or "").strip():
            E("param_source_missing", f"parameters[{i}] 缺 name")
            continue
        ok, code, detail = resolve_source(p.get("source"), input_dir) if input_dir else (True, "", "")
        if not ok:
            E(code, f"{p.get('name')}: {detail}")
        elif input_dir:
            # 值一致性：能定位到就比对
            val = p.get("value")
            if val not in (None, "") and "=" in detail:
                srcval = detail.split("=", 1)[1]
                if not same_value(val, srcval):
                    E("param_value_mismatch",
                      f"{p.get('name')} 表中写 {val}，来源 {detail.split('=')[0]} 为 {srcval}")
        if not str(p.get("unit") or "").strip() and num(p.get("value")) is not None:
            W("unit_missing", f"{p.get('name')} 无数值单位（无量纲请在 unit 写 1 或 '-'）")

    # 5. 证据逐字
    for i, e in enumerate(evidence):
        if not isinstance(e, dict):
            continue
        ok, code, detail = resolve_source(e.get("source") or e, input_dir) if input_dir else (True, "", "")
        if not ok and code == "evidence_not_verbatim":
            E("evidence_not_verbatim", f"evidence[{i}]: {detail}")

    # 6. 数据集
    for i, d in enumerate(datasets):
        if not isinstance(d, dict):
            continue
        if not str(d.get("version") or "").strip():
            W("dataset_version_missing", f"datasets[{i}] {d.get('name','?')} 缺 version")
        sp = d.get("split") or {}
        size = num(d.get("size"))
        if isinstance(sp, dict) and sp:
            good = {k: num(v) for k, v in sp.items() if num(v) is not None}
            if len(good) >= 2:
                total = sum(good.values())
                is_counts = size is not None and abs(total - size) <= max(1.0, size * 0.005)
                is_pct = abs(total - 100) <= 0.6
                is_ratio = abs(total - 1) <= 0.006
                if not (is_counts or is_pct or is_ratio):
                    E("split_sum_mismatch",
                      f"datasets[{i}] split 之和 {total:g}：既不等于总数 {size}，也不是 100% 或 1.0")
        ratio = d.get("split_ratio") or {}
        if isinstance(ratio, dict) and ratio:
            vals = [num(v) for v in ratio.values() if num(v) is not None]
            if len(vals) >= 2 and abs(sum(vals) - 1) > 0.006 and abs(sum(vals) - 100) > 0.6:
                E("split_sum_mismatch", f"datasets[{i}] split_ratio 之和 {sum(vals):g}，不是 1.0 或 100%")

    # 7. 对照
    for i, b in enumerate(baselines):
        if not isinstance(b, dict):
            continue
        nm = b.get("name") or f"baselines[{i}]"
        if not str(b.get("version") or "").strip():
            W("baseline_version_missing", f"{nm} 未写基线版本")
        if b.get("same_budget") is None:
            W("baseline_budget_unknown", f"{nm} 未声明是否同预算（same_budget）")
        if not str(b.get("metric") or "").strip():
            W("baseline_metric_missing", f"{nm} 未写评价指标")

    # 8. 复现
    if any(str(p.get("name", "")).lower() in ("seed", "random_seed", "seed_value") for p in params if isinstance(p, dict)):
        seeds = repro.get("seeds") if isinstance(repro, dict) else None
        if not seeds:
            W("seed_not_carried", "参数中存在 seed，建议同步写入 reproducibility.seeds")
    if isinstance(repro, dict):
        if not str(repro.get("command") or "").strip():
            W("repro_command_missing", "reproducibility.command 为空，读者无法照做")
        if not str(repro.get("environment") or "").strip():
            W("repro_environment_missing", "reproducibility.environment 为空，缺软件/硬件版本")

    # 9. 限制
    if not limits:
        W("limitations_missing", "limitations 为空：建议把限制落到具体失效场景")
    for i, l in enumerate(limits):
        txt = l if isinstance(l, str) else str(l.get("text") or l.get("scope") or "")
        txt = txt.strip()
        if len(txt) < 16 or GENERIC_LIMIT.match(txt):
            W("limitation_generic", f"limitations[{i}] 过于笼统：{txt[:40]!r}")
        elif not (SCENARIO_RE.search(txt) and FAILURE_RE.search(txt)):
            W("limitation_generic", f"limitations[{i}] 未指向具体失效场景：{txt[:40]!r}")

    # 10. 占位符
    hits = PLACEHOLDER_RE.findall(prose)
    if hits:
        E("placeholder_found", f"正文含占位符：{sorted(set(h if isinstance(h, str) else h[0] for h in hits))[:5]}")

    # 11. 缺口登记
    markers = MARKER_RE.findall(prose)
    if len(markers) > len(gaps):
        W("gaps_untracked", f"正文有 {len(markers)} 处缺口标记，但 unanswered_parts 只有 {len(gaps)} 条")
    for i, g in enumerate(gaps):
        if isinstance(g, dict):
            if not str(g.get("item") or "").strip():
                W("gaps_untracked", f"unanswered_parts[{i}] 缺 item")
            if not str(g.get("why") or g.get("reason") or "").strip():
                W("gap_without_reason", f"unanswered_parts[{i}] 未说明为何无法确认")

    # 12. 重复载荷
    seen = {}
    for k, v in draft.items():
        if k in ("verification", "artifacts", "status_reason", "notes", "case_id"):
            continue
        if isinstance(v, (list, dict)) and len(json.dumps(v, ensure_ascii=False)) > 40:
            kk = json.dumps(v, ensure_ascii=False, sort_keys=True)
            if kk in seen:
                W("duplicate_payload", f"{k} 与 {seen[kk]} 内容完全相同，建议保留一处")
            else:
                seen[kk] = k

    # 13. 产物
    if artifacts_dir:
        for a in draft.get("artifacts") or []:
            rel = a.get("path") if isinstance(a, dict) else str(a)
            if not rel:
                continue
            if not (Path(artifacts_dir) / rel).is_file():
                E("artifact_missing", f"声明的产物不存在：{rel}")

    # 14. 来源冲突（抽取阶段）
    if params_doc:
        for m in params_doc.get("parameters") or []:
            if m.get("conflict"):
                W("conflicting_sources",
                  f"{m['name']} 在不同材料中取值不一致：{m.get('candidates')}")
            if m.get("static_drift"):
                W("declared_observed_drift",
                  f"{m['name']} 配置声明 {m.get('value')}，日志/代码实测 {m.get('static_drift')}")

    dims = [
        ("elements_and_coverage", {"missing_element", "element_gap_declared"}),
        ("numbers_traceable", {"number_not_traceable"}),
        ("prose_table_aligned", {"prose_param_mismatch"}),
        ("sources_grounded", {"param_source_missing", "param_source_unresolved",
                              "param_value_mismatch", "evidence_not_verbatim",
                              "declared_observed_drift"}),
        ("datasets_consistent", {"split_sum_mismatch", "dataset_version_missing"}),
        ("baselines_comparable", {"baseline_budget_unknown", "baseline_version_missing",
                                  "baseline_metric_missing"}),
        ("reproducibility_complete", {"seed_not_carried", "repro_command_missing",
                                      "repro_environment_missing"}),
        ("limitations_specific", {"limitations_missing", "limitation_generic"}),
        ("placeholders_absent", {"placeholder_found"}),
        ("gaps_tracked", {"gaps_untracked", "gap_without_reason"}),
        ("payload_normalized", {"duplicate_payload"}),
        ("artifacts_attached", {"artifact_missing"}),
        ("sources_conflict_free", {"conflicting_sources"}),
    ]
    checks = []
    for name, codes in dims:
        has_err = any(e["code"] in codes for e in errs)
        has_warn = any(w["code"] in codes for w in warns)
        if has_err:
            status, detail = "fail", "; ".join(e["detail"] for e in errs if e["code"] in codes)[:300]
        elif has_warn:
            status, detail = "warn", "; ".join(w["detail"] for w in warns if w["code"] in codes)[:300]
        else:
            status, detail = "pass", ""
        checks.append({"name": name, "status": status, "detail": detail})

    return {
        "schema": SCHEMA_QA,
        "version": VERSION,
        "all_passed": not errs,
        "error_count": len(errs),
        "warning_count": len(warns),
        "errors": errs,
        "warnings": warns,
        "checks": checks,
        "metrics": {
            "prose_chars": len(prose),
            "steps": len(steps),
            "parameters": len(params),
            "datasets": len(datasets),
            "baselines": len(baselines),
            "limitations": len(limits),
            "gaps": len(gaps),
            "untraced_numbers": len(set(untraced)),
        },
    }


# ---------------------------------------------------------------- 装配

def render_parameter_csv(params) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["name", "value", "unit", "target", "source_file", "source_locator", "quote"])
    for p in params:
        if not isinstance(p, dict):
            continue
        src = p.get("source") or {}
        w.writerow([p.get("name", ""), p.get("value", ""), p.get("unit", ""), p.get("target", ""),
                    src.get("file", ""), src.get("locator", ""), src.get("quote", "")])
    return buf.getvalue()


def cmd_check(args):
    draft = load_json(args.draft)
    case = load_json(args.case) if args.case else None
    params_doc = load_json(args.params) if args.params else None
    rep = run_checks(draft, case, Path(args.input_dir) if args.input_dir else None,
                     Path(args.artifacts_dir) if args.artifacts_dir else None, params_doc)
    dump_json(args.out, rep)
    print(json.dumps({"out": posix(args.out), "all_passed": rep["all_passed"],
                      "errors": rep["error_count"], "warnings": rep["warning_count"]},
                     ensure_ascii=False))
    if args.strict and rep["error_count"] > 0:
        return 1
    return 0


def cmd_finalize(args):
    case = load_json(args.case)
    out_path = Path(args.out)
    out_dir = Path(args.out_dir) if args.out_dir else out_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.status == "refused":
        res = base_skeleton(case)
        res.update({
            "case_id": case.get("case_id") or case.get("id") or "",
            "status": "refused",
            "case_status": "incomplete",
            "overall": "n/a",
            "status_reason": args.reason or "材料不足以支撑方法与实验章节，已拒绝生成。",
            "methods_and_experiments": "",
            "steps": [], "parameters": [], "datasets": [], "baselines": [],
            "experimental_setup": {}, "reproducibility": {}, "limitations": [],
            "evidence": [], "unanswered_parts": [], "uncertainty": [], "changes": [],
            "artifacts": [], "verification": {"checks": [], "summary": "refused"},
        })
        dump_json(out_path, res)
        print(json.dumps({"out": posix(out_path), "status": "refused"}, ensure_ascii=False))
        return 0

    params_doc = None
    if args.params and Path(args.params).is_file():
        try:
            params_doc = load_json(args.params)
        except Exception:  # noqa: BLE001
            params_doc = None
    input_dir = Path(args.input_dir) if args.input_dir else None

    salvage_notes = ""
    draft = None
    if args.draft and Path(args.draft).is_file():
        try:
            draft = load_json(args.draft)
        except Exception as exc:  # noqa: BLE001
            salvage_notes = "draft.json 解析失败（%s），已走兜底路径。" % str(exc)[:80]
    elif args.draft:
        salvage_notes = "draft.json 不存在（%s），已走兜底路径。" % args.draft
    else:
        salvage_notes = "未提供 draft.json，已走兜底路径。"

    salvage_used = False
    if draft is None:
        salvage_used = True
        # 兜底：没有可用草稿也必须写出 result.json（含参数表与缺口），不让上层拿到空结果
        if params_doc is None and input_dir and input_dir.is_dir():
            try:
                params_doc = extract_doc(input_dir)
            except Exception:  # noqa: BLE001
                params_doc = None
        draft = salvage_draft(params_doc, case)
        draft["notes"] = (salvage_notes + " " + draft.get("notes", "")).strip()

    # 写入可编辑产物（先落盘，再做产物存在性检查）
    md_path = out_dir / "methods_and_experiments.md"
    md_text = prose_of(draft)
    body = md_text if md_text.endswith("\n") else md_text + "\n"
    with open(md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)
    csv_path = out_dir / "parameter_table.csv"
    with open(csv_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_parameter_csv(draft.get("parameters") or []))

    # 先落一版可用的中间结果，保证 artifacts 里的 result.json 真实存在（也便于超时前保底）
    provisional = base_skeleton(case)
    provisional.update({
        "case_id": draft.get("case_id") or case.get("case_id") or case.get("id") or "",
        "status": "partial", "case_status": "incomplete", "overall": "n/a",
        "status_reason": "装配中：已写入正文与参数表，正在执行校验。",
        "methods_and_experiments": md_text,
    })
    dump_json(out_path, provisional)

    # 产物清单：result.json 在写盘后必然存在，先登记路径；其余按实际体积登记
    artifacts = [{"name": "result.json", "path": posix(out_path.name), "format": "json"}]
    for name, p, fmt in (("methods_and_experiments.md", md_path, "markdown"),
                         ("parameter_table.csv", csv_path, "csv")):
        if p.is_file():
            try:
                rel = posix(Path(os.path.relpath(p, out_path.parent)))
            except ValueError:
                rel = posix(p)
            artifacts.append({"name": name, "path": rel, "format": fmt,
                              "bytes": p.stat().st_size})

    merged = dict(draft)
    merged["artifacts"] = artifacts

    # 校验结果：传了 --qa 用传的，没传就内部重跑（不允许 fail-open）
    if args.qa and Path(args.qa).is_file():
        qa = load_json(args.qa)
        qa_source = "provided"
    else:
        qa = run_checks(merged, case, input_dir, out_dir, params_doc)
        qa_source = "internal"

    errs = qa.get("errors") or []
    warns = qa.get("warnings") or []
    gaps = merged.get("unanswered_parts") or []

    passed = sum(1 for c in qa.get("checks", []) if c["status"] == "pass")
    total = len(qa.get("checks", []))

    res = base_skeleton(case)
    res.update({
        "case_id": merged.get("case_id") or case.get("case_id") or case.get("id") or "",
        "methods_and_experiments": md_text,
        "steps": merged.get("steps") or [],
        "parameters": merged.get("parameters") or [],
        "datasets": merged.get("datasets") or [],
        "baselines": merged.get("baselines") or [],
        "experimental_setup": merged.get("experimental_setup") or {},
        "reproducibility": merged.get("reproducibility") or {},
        "limitations": merged.get("limitations") or [],
        "evidence": merged.get("evidence") or [],
        "unanswered_parts": gaps,
        "uncertainty": merged.get("uncertainty") or [],
        "changes": merged.get("changes") or [],
        "artifacts": artifacts,
        "verification": {
            "checks": qa.get("checks") or [],
            "summary": "%d/%d 维通过，%d error，%d warning（校验来源：%s）" % (passed, total, len(errs), len(warns), qa_source),
            "qa_source": qa_source,
        },
        "notes": merged.get("notes") or "",
    })

    # 其余契约键：先按别名回填，再按类型兜底（不回填 null）；真填不出的登记为缺口
    known = {"case_id", "status", "case_status", "overall", "status_reason",
             "methods_and_experiments", "steps", "parameters", "datasets", "baselines",
             "experimental_setup", "reproducibility", "limitations", "evidence",
             "unanswered_parts", "uncertainty", "changes", "artifacts", "verification", "notes"}

    def _has_value(v):
        if v is None:
            return False
        if isinstance(v, str):
            return bool(v.strip())
        if isinstance(v, (list, dict)):
            return bool(v)
        return True

    for k, typ in contract_fields(case).items():
        if k in res and _has_value(res[k]):
            continue
        alias = ALIASES.get(k.lower())
        if alias and merged.get(alias) not in (None, ""):
            res[k] = coerce_by_type(merged[alias], typ)
        else:
            res[k] = coerce_by_type(None, typ)
            if k not in known and res[k] in ("", [], {}, 0.0, False):
                gaps.append({"item": k, "why": "output_contract 声明该键，但材料与草稿均无对应内容"})
    res["unanswered_parts"] = gaps

    if errs or salvage_used:
        overall, status = "fail", "partial"
    elif warns:
        overall, status = "warn", "success"
    else:
        overall, status = "pass", "success"
    case_status = "complete" if (not errs and not salvage_used) else "incomplete"
    reason = ("章节已装配：%d 个参数（%d 个带来源定位）、%d 个数据集、%d 条对照、%d 条限制；"
              "校验 %d/%d 维通过，error=%d warning=%d，缺口 %d 条。"
              % (len(merged.get("parameters") or []),
                 sum(1 for p in (merged.get("parameters") or []) if isinstance(p, dict) and (p.get("source") or {}).get("file")),
                 len(merged.get("datasets") or []), len(merged.get("baselines") or []),
                 len(merged.get("limitations") or []), passed, total, len(errs), len(warns), len(gaps)))
    if salvage_notes:
        reason = salvage_notes + " " + reason
    res.update({"status": status, "overall": overall, "case_status": case_status, "status_reason": reason})

    dump_json(out_path, res)
    print(json.dumps({"out": posix(out_path), "status": status, "overall": overall,
                      "case_status": case_status, "errors": len(errs), "warnings": len(warns),
                      "artifacts": len(artifacts), "qa_source": qa_source}, ensure_ascii=False))
    if errs:
        for e in errs[:8]:
            print("  [error] %s: %s" % (e["code"], e["detail"]), file=sys.stderr)
    # 退出码只表示"结果是否写出"；合格与否写在 result.json 的 status/overall 里，
    # 避免部分交付被上层当成运行失败而丢弃。
    return 0


# ---------------------------------------------------------------- 契约验证

def cmd_validate(args):
    case = load_json(args.case)
    res = load_json(args.result)
    errors = []
    fields = contract_fields(case)
    for k, typ in fields.items():
        if k not in res:
            errors.append({"code": "contract_key_missing", "key": k})
            continue
        v = res[k]
        t = (typ or "").lower()
        want = {"array": list, "list": list, "object": dict, "dict": dict,
                "string": str, "number": (int, float), "integer": int, "boolean": bool}.get(t)
        if want and not isinstance(v, want):
            errors.append({"code": "contract_type_mismatch", "key": k,
                           "expected": t, "got": type(v).__name__})
        if v is None:
            errors.append({"code": "contract_value_null", "key": k})
    if res.get("status") not in ("success", "partial", "refused"):
        errors.append({"code": "status_invalid", "value": res.get("status")})
    if res.get("overall") not in ("pass", "warn", "fail", "n/a"):
        errors.append({"code": "overall_invalid", "value": res.get("overall")})
    if res.get("overall") == "fail" and res.get("status") == "success":
        errors.append({"code": "status_overclaim", "detail": "overall=fail 但 status=success"})
    base = Path(args.result).parent
    for a in res.get("artifacts") or []:
        rel = a.get("path") if isinstance(a, dict) else str(a)
        if rel and not (base / rel).is_file():
            errors.append({"code": "artifact_missing", "path": rel})
    report = {"valid": not errors, "errors": errors, "status": res.get("status"),
              "overall": res.get("overall"), "case_id": res.get("case_id")}
    dump_json(args.out, report) if args.out else None
    print(json.dumps(report, ensure_ascii=False))
    return 0 if not errors else 1


# ---------------------------------------------------------------- CLI

def build_parser():
    ap = argparse.ArgumentParser(prog="methods_tool", description="方法与实验章节写作：抽取/校验/装配")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("inspect", help="扫描输入目录")
    p.add_argument("--input-dir", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("extract", help="抽取参数与来源")
    p.add_argument("--input-dir", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("init", help="按契约生成骨架")
    p.add_argument("--case", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--params", default=None, help="可选：extract 的输出；给出时机械预填 parameters[]")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("check", help="确定性校验")
    p.add_argument("--draft", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--case", default=None)
    p.add_argument("--params", default=None)
    p.add_argument("--input-dir", default=None)
    p.add_argument("--artifacts-dir", default=None)
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("finalize", help="装配终版结果")
    p.add_argument("--case", required=True)
    p.add_argument("--draft", default=None)
    p.add_argument("--params", default=None)
    p.add_argument("--qa", default=None)
    p.add_argument("--input-dir", default=None)
    p.add_argument("--out", required=True)
    p.add_argument("--out-dir", default=None)
    p.add_argument("--status", default="auto", choices=["auto", "refused"])
    p.add_argument("--reason", default=None)
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("validate", help="契约校验")
    p.add_argument("--case", required=True)
    p.add_argument("--result", required=True)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_validate)

    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
