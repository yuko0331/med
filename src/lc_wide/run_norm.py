"""让外部模型（codex = GPT-6.2 Astra，agy = Gemini 4 Carbon）逐篇把处方组成换算成 wt%，并给出释放实验的投药量。

用法：
  python3 -I src/lc_wide/run_norm.py --model codex|agy [--ids ids.txt] [--total data/raw/extraction/lc_total_v1.json]
      [--out data/raw/wide/norm_v1] [--jobs 5] [--timeout 1500] [--agy-model gemini-4-carbon-high]
  --ids 不给时取总库里所有有释放曲线的文献。
每篇的材料包：已提取的处方记录（组成、记法说明、额外组分、备注、药物信息）、释放实验、只出现在释放实验里的标签、
非 % 单位的释放曲线，加上全文。提示词见 prompt_norm_v1.md，统一组分名表见 vocab.py。
每篇在独立的空临时目录里跑，模型碰不到仓库文件；codex 用只读沙箱，agy 用 --sandbox。
输出：<out>/<model>/<study_id>.json（解析好的 JSON）、<study_id>.raw.txt、run_log.tsv；材料包存在 <out>/packets/。
"""
import argparse, json, os, re, subprocess, tempfile, time, collections
from concurrent.futures import ThreadPoolExecutor
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from vocab import table_for_prompt  # noqa: E402

TAGS = {"codex": "gpt-6.2-astra@codex", "agy": "gemini-4-carbon@agy"}
MD_DIRS = {"pmc": "data/fulltext/pmc_md", "handoff_pdf": "data/fulltext/handoff_md"}
AGY_MODEL = "gemini-4-carbon-high"


def packet(p):
    """一篇文献的材料包（不含全文）"""
    forms = []
    for f in p.get("formulations", []):
        x = {"label": f["label"], "comp": f.get("comp") or {}, "extra": f.get("extra") or {},
             "drug_loaded": f.get("drug_loaded"), "note": f.get("note")}
        for k in ("comp_alias", "comp_alt", "comp_sources"):     # 另一模型的叫法 / 冲突时的另一组数 / 并集来源
            if f.get(k):
                x[k] = f[k]
        forms.append(x)
    flabels = {f["label"] for f in forms}
    tests, rel_only, nonpct = [], [], []
    for t in p.get("release", []):
        tests.append({k: t.get(k) for k in ("test", "labels", "sample", "medium", "volume_ml", "apparatus", "figure")})
        for lab in t.get("labels") or []:
            if lab not in flabels and lab not in rel_only:
                rel_only.append(lab)
        for q in t.get("points", []):
            if q.get("label") and q["label"] not in flabels and q["label"] not in rel_only:
                rel_only.append(q["label"])
        if t.get("points_fig_raw"):
            g = collections.defaultdict(list)
            for q in t["points_fig_raw"]:
                g[(q.get("label"), q.get("unit"))].append(q.get("value"))
            for (lab, unit), vals in g.items():
                nums = [v for v in vals if isinstance(v, (int, float))]
                nonpct.append({"test": t.get("test"), "label": lab, "unit": unit, "n_points": len(vals),
                               "max_value": max(nums) if nums else None})
    return {"study_id": p["study_id"], "drug": p.get("drug"), "comp_unit": p.get("comp_unit"),
            "FORMULATIONS": forms, "RELEASE_TESTS": tests, "RELEASE_ONLY_LABELS": rel_only, "NON_PERCENT_SERIES": nonpct}


ADDENDUM = None   # 追加说明（如 prompt_norm_v1b_addendum.md：非水性混合物按理想混合估算密度）


def build_prompt(pk, md_path):
    instr = open(os.path.join(HERE, "prompt_norm_v1.md"), encoding="utf-8").read().replace("{VOCAB_TABLE}", table_for_prompt())
    if ADDENDUM:
        instr += "\n\n" + open(ADDENDUM, encoding="utf-8").read()
    art = open(md_path, encoding="utf-8").read()
    parts = [instr, "## INPUT"]
    for k in ("study_id", "drug", "comp_unit"):
        parts.append(f"{k}: {json.dumps(pk[k], ensure_ascii=False)}")
    for k in ("FORMULATIONS", "RELEASE_TESTS", "RELEASE_ONLY_LABELS", "NON_PERCENT_SERIES"):
        parts.append(f"### {k}\n{json.dumps(pk[k], ensure_ascii=False, indent=1)}")
    parts.append(f"## ARTICLE\n\n{art}\n\n## END OF ARTICLE\n\nReturn only the JSON object.")
    return "\n\n".join(parts)


def parse_json(text):
    t = re.sub(r"^```(?:json)?\s*", "", text.strip())
    t = re.sub(r"\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j < 0:
        raise ValueError("no JSON object")
    return json.loads(t[i:j + 1])


def run_one(model, sid, prompt, out_dir, timeout, agy_model):
    t0 = time.time()
    raw_path = os.path.join(out_dir, f"{sid}.raw.txt")
    try:
        with tempfile.TemporaryDirectory(prefix=f"lcw_{model}_") as wd:
            if model == "codex":
                last = os.path.join(wd, "last.txt")
                cmd = ["codex", "exec", "-m", "gpt-6.2-astra", "-c", 'model_reasoning_effort="high"',
                       "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "-C", wd, "-o", last, "-"]
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=wd)
                reply = open(last, encoding="utf-8").read() if os.path.exists(last) else ""
            else:
                cmd = ["agy", "-p", prompt, "--model", agy_model, "--output-format", "text",
                       "--print-timeout", f"{timeout}s", "--sandbox"]
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 60, cwd=wd)
                reply = p.stdout
    except subprocess.TimeoutExpired:
        return sid, "timeout", time.time() - t0, -9
    open(raw_path, "w", encoding="utf-8").write(reply + ("\n\n[stderr]\n" + p.stderr[-3000:] if p.returncode else ""))
    dt = time.time() - t0
    try:
        d = parse_json(reply)
        d["_normalised_by"] = TAGS[model] + ("" if model == "codex" else f"({agy_model})") + "@prompt_norm_v1" + \
            ("+" + os.path.basename(ADDENDUM) if ADDENDUM else "")
        json.dump(d, open(os.path.join(out_dir, f"{sid}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return sid, "ok", dt, p.returncode
    except Exception as e:
        return sid, f"parse_fail:{type(e).__name__}", dt, p.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=list(TAGS), required=True)
    ap.add_argument("--ids")
    ap.add_argument("--total", default="data/raw/extraction/lc_total_v1.json")
    ap.add_argument("--labels", default="data/processed/lc_total_v1/release_labels.csv")
    ap.add_argument("--out", default="data/raw/wide/norm_v1")
    ap.add_argument("--jobs", type=int, default=5)
    ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--retry", type=int, default=1)
    ap.add_argument("--agy-model", default=AGY_MODEL)
    ap.add_argument("--addendum", help="追加到提示词后的说明文件")
    ap.add_argument("--subdir", help="输出子目录名（默认用模型名，第二轮可用 codex_v1b 之类）")
    a = ap.parse_args()
    global ADDENDUM
    ADDENDUM = a.addendum
    papers = {p["study_id"]: p for p in json.load(open(a.total, encoding="utf-8"))["papers"]}
    if a.ids:
        ids = [l.strip() for l in open(a.ids) if l.strip()]
    else:
        import csv
        ids = sorted({r["study_id"] for r in csv.DictReader(open(a.labels, encoding="utf-8-sig"))})
    out_dir = os.path.join(a.out, a.subdir or a.model)
    pk_dir = os.path.join(a.out, "packets")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(pk_dir, exist_ok=True)
    prompts = {}
    for sid in ids:
        p = papers[sid]
        pk = packet(p)
        json.dump(pk, open(os.path.join(pk_dir, f"{sid}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        prompts[sid] = build_prompt(pk, os.path.join(MD_DIRS[p["batch"]], f"{sid}.md"))
    todo = [s for s in ids if not os.path.exists(os.path.join(out_dir, f"{s}.json"))]
    log = open(os.path.join(out_dir, "run_log.tsv"), "a")
    for attempt in range(a.retry + 1):
        if not todo:
            break
        with ThreadPoolExecutor(max_workers=a.jobs) as ex:
            futs = [ex.submit(run_one, a.model, s, prompts[s], out_dir, a.timeout, a.agy_model) for s in todo]
            results = []
            for f in futs:
                try:
                    r = f.result()
                except Exception as e:
                    r = ("?", f"error:{type(e).__name__}", 0, -1)
                results.append(r)
                log.write("\t".join(map(str, (*r, attempt))) + "\n")
                log.flush()
                print("\t".join(map(str, r)), flush=True)
        todo = [r[0] for r in results if r[1] != "ok" and r[0] != "?"]
    print(f"done; failed: {todo}")


if __name__ == "__main__":
    main()
