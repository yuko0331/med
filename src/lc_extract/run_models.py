"""让外部模型（codex = GPT-6.2 Astra，agy = Gemini 4 Carbon）按 prompt_v1 逐篇提取，并行跑。

用法：
  python3 -I src/lc_extract/run_models.py --model codex|agy --ids ids.txt \
      --md data/fulltext/pmc_md --out data/raw/extraction/lc_v1 [--jobs 4] [--timeout 1500]
ids.txt：每行一个 PMID（对应 <md>/<pmid>.md）。
输出：<out>/<model>/<pmid>.json（解析好的 JSON）、<pmid>.raw.txt（原始回复）、run_log.tsv。
每篇在独立的空临时目录里跑，模型碰不到仓库文件；只读沙箱。
"""
import argparse, json, os, subprocess, tempfile, time, re
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = {
    "codex": {"tag": "gpt-6.2-astra@codex"},
    "agy": {"tag": "gemini-4-carbon-high@agy"},
}


EXTRA = None   # 追加的侧重说明（如相态文献用 prompt_v1_phase_addendum.md）


def build_prompt(md_path):
    instr = open(os.path.join(HERE, "prompt_v1.md"), encoding="utf-8").read()
    if EXTRA:
        instr += "\n\n" + open(EXTRA, encoding="utf-8").read()
    example = open(os.path.join(HERE, "example_v1.json"), encoding="utf-8").read()
    article = open(md_path, encoding="utf-8").read()
    return (f"{instr}\n\n## Example output (for a DIFFERENT article, format reference only)\n\n{example}\n\n"
            f"## ARTICLE\n\n{article}\n\n## END OF ARTICLE\n\n"
            "Return only the JSON object for the article above.")


def parse_json(text):
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j < 0:
        raise ValueError("no JSON object")
    return json.loads(t[i:j + 1])


def run_one(model, pmid, md_dir, out_dir, timeout):
    t0 = time.time()
    try:
        return _run_one(model, pmid, md_dir, out_dir, timeout, t0)
    except subprocess.TimeoutExpired:
        return pmid, "timeout", time.time() - t0, -9


def _run_one(model, pmid, md_dir, out_dir, timeout, t0):
    prompt = build_prompt(os.path.join(md_dir, f"{pmid}.md"))
    raw_path = os.path.join(out_dir, f"{pmid}.raw.txt")
    with tempfile.TemporaryDirectory(prefix=f"lcx_{model}_") as wd:
        if model == "codex":
            last = os.path.join(wd, "last.txt")
            cmd = ["codex", "exec", "-m", "gpt-6.2-astra", "-c", 'model_reasoning_effort="high"',
                   "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "-C", wd, "-o", last, "-"]
            p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=wd)
            reply = open(last, encoding="utf-8").read() if os.path.exists(last) else ""
        else:
            cmd = ["agy", "-p", prompt, "--model", "gemini-4-carbon-high", "--output-format", "text",
                   "--print-timeout", f"{timeout}s", "--sandbox"]
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 60, cwd=wd)
            reply = p.stdout
    open(raw_path, "w", encoding="utf-8").write(reply + ("\n\n[stderr]\n" + p.stderr[-3000:] if p.returncode else ""))
    dt = time.time() - t0
    try:
        d = parse_json(reply)
        d["_extracted_by"] = MODELS[model]["tag"] + "@prompt_v1" + ("+" + os.path.basename(EXTRA) if EXTRA else "")
        json.dump(d, open(os.path.join(out_dir, f"{pmid}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return pmid, "ok", dt, p.returncode
    except Exception as e:
        return pmid, f"parse_fail:{type(e).__name__}", dt, p.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=list(MODELS), required=True)
    ap.add_argument("--ids", required=True)
    ap.add_argument("--md", default="data/fulltext/pmc_md")
    ap.add_argument("--out", default="data/raw/extraction/lc_v1")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--retry", type=int, default=1)
    ap.add_argument("--extra", help="追加到提示词后的侧重说明文件")
    a = ap.parse_args()
    global EXTRA
    EXTRA = a.extra
    out_dir = os.path.join(a.out, a.model)
    os.makedirs(out_dir, exist_ok=True)
    ids = [l.strip() for l in open(a.ids) if l.strip()]
    todo = [p for p in ids if not os.path.exists(os.path.join(out_dir, f"{p}.json"))]
    log = open(os.path.join(out_dir, "run_log.tsv"), "a")
    for attempt in range(a.retry + 1):
        if not todo:
            break
        with ThreadPoolExecutor(max_workers=a.jobs) as ex:
            futs = [ex.submit(run_one, a.model, p, a.md, out_dir, a.timeout) for p in todo]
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
