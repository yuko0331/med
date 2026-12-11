"""让外部模型（codex = GPT-6.2 Astra，agy = Gemini 4 Carbon）按 prompt_fig_v1 逐张扒图，并行跑。

用法：
  python3 -I src/lc_extract/run_figs.py --model codex|agy --ids task_ids.txt \
      [--tasks data/raw/extraction/lc_v1_fig/tasks.json] [--prep data/fulltext/pmc_fig_prep] \
      [--out data/raw/extraction/lc_v1_fig] [--jobs 5] [--timeout 900]
每个任务给两张图：original.png（原图）和 grid.png（叠像素网格的读数图），外加图注和文字提取的上下文。
每张图在独立的空临时目录里跑，模型只看得到这两张图；codex 用只读沙箱，agy 用 --sandbox。
输出：<out>/<model>/<task_id>.json、<task_id>.raw.txt、run_log.tsv
"""
import argparse, json, os, re, shutil, subprocess, tempfile, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
TAGS = {"codex": "gpt-6.2-astra@codex", "agy": "gemini-4-carbon-high@agy"}
AGY_MODEL = "gemini-4-carbon-high"


def context(t, meta):
    w, h = meta["size"]
    lines = [f"task_id: {t['task_id']}",
             f"ORIGINAL image size: {w} x {h} px. The GRID image is enlarged {meta['scale']}x with margins; "
             f"its labels are ORIGINAL pixels (major step {meta['step']} px, minor step {meta['minor']} px).",
             f"figure label: {t['label']}",
             f"caption: {t['caption'] or '(no caption in the XML)'}",
             "text extraction says this figure contains:"]
    for r in t["release"]:
        lines.append(f"- release test: \"{r['test']}\"; panel: {r['panel'] or 'not specified'} "
                     f"(figure field: {r['figure_field']}); formulation labels in the text: {json.dumps(r['labels'], ensure_ascii=False)}; "
                     f"apparatus: {r['apparatus']}; medium: {r['medium']}; sampling (text): {r['sampling_raw']}; "
                     f"duration (text): {r['duration_raw']}")
    for x in t["phase"]:
        lines.append(f"- phase diagram (panel {x['panel'] or 'not specified'}): {x['what']} [source: {x['src']}]")
    for e in t["extra"]:
        lines.append(f"- {e['kind']} figure mentioned in the to-digitize list: {e['item']}")
    return "\n".join(lines)


def build_prompt(t, meta, model):
    instr = open(os.path.join(HERE, "prompt_fig_v1.md"), encoding="utf-8").read()
    how = ("The two attached images are ORIGINAL (first) and GRID (second)." if model == "codex" else
           "The two images are files in the current directory: original.png (ORIGINAL) and grid.png (GRID). "
           "Open and view both image files before answering. Do not create or modify any files.")
    return f"{instr}\n\n## CONTEXT\n\n{how}\n\n{context(t, meta)}\n\n## END OF CONTEXT\n\nReturn only the JSON object."


def parse_json(text):
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j < 0:
        raise ValueError("no JSON object")
    return json.loads(t[i:j + 1])


def run_one(model, t, meta, prep, out_dir, timeout):
    t0 = time.time()
    try:
        return _run_one(model, t, meta, prep, out_dir, timeout, t0)
    except subprocess.TimeoutExpired:
        return t["task_id"], "timeout", round(time.time() - t0), -9


def _run_one(model, t, meta, prep, out_dir, timeout, t0):
    tid = t["task_id"]
    prompt = build_prompt(t, meta, model)
    with tempfile.TemporaryDirectory(prefix=f"lcfig_{model}_") as wd:
        for f in ("original.png", "grid.png"):
            shutil.copy(os.path.join(prep, tid, f), os.path.join(wd, f))
        if model == "codex":
            last = os.path.join(wd, "last.txt")
            cmd = ["codex", "exec", "-m", "gpt-6.2-astra", "-c", 'model_reasoning_effort="high"',
                   "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "-C", wd, "-o", last,
                   "-i", os.path.join(wd, "original.png"), "-i", os.path.join(wd, "grid.png"), "-"]
            p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=wd)
            reply = open(last, encoding="utf-8").read() if os.path.exists(last) else ""
        else:
            cmd = ["agy", "-p", prompt, "--model", AGY_MODEL, "--output-format", "text",
                   "--print-timeout", f"{timeout}s", "--sandbox"]
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 60, cwd=wd)
            reply = p.stdout
    open(os.path.join(out_dir, f"{tid}.raw.txt"), "w", encoding="utf-8").write(
        reply + ("\n\n[stderr]\n" + p.stderr[-3000:] if p.returncode else ""))
    dt = round(time.time() - t0)
    try:
        d = parse_json(reply)
        d["_digitized_by"] = (TAGS[model] if model == "codex" else f"{AGY_MODEL}@agy") + "@prompt_fig_v1"
        d["_image"] = meta
        json.dump(d, open(os.path.join(out_dir, f"{tid}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return tid, "ok", dt, p.returncode
    except Exception as e:
        return tid, f"parse_fail:{type(e).__name__}", dt, p.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=list(TAGS), required=True)
    ap.add_argument("--ids", required=True)
    ap.add_argument("--tasks", default="data/raw/extraction/lc_v1_fig/tasks.json")
    ap.add_argument("--prep", default="data/fulltext/pmc_fig_prep")
    ap.add_argument("--out", default="data/raw/extraction/lc_v1_fig")
    ap.add_argument("--jobs", type=int, default=5)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--retry", type=int, default=1)
    ap.add_argument("--agy-model", default="gemini-4-carbon-high", help="agy 的模型，如 gemini-4-carbon-medium")
    a = ap.parse_args()
    global AGY_MODEL
    AGY_MODEL = a.agy_model
    tasks = {t["task_id"]: t for t in json.load(open(a.tasks, encoding="utf-8"))["tasks"]}
    meta = json.load(open(os.path.join(a.prep, "prep_meta.json")))
    out_dir = os.path.join(a.out, a.model)
    os.makedirs(out_dir, exist_ok=True)
    ids = [l.strip() for l in open(a.ids) if l.strip()]
    todo = [i for i in ids if meta.get(i, {}).get("status") == "ok" and not os.path.exists(os.path.join(out_dir, f"{i}.json"))]
    log = open(os.path.join(out_dir, "run_log.tsv"), "a")
    for attempt in range(a.retry + 1):
        if not todo:
            break
        with ThreadPoolExecutor(max_workers=a.jobs) as ex:
            futs = [ex.submit(run_one, a.model, tasks[i], meta[i], a.prep, out_dir, a.timeout) for i in todo]
            results = []
            for f in futs:
                try:
                    r = f.result()
                except Exception as e:
                    r = ("?", f"error:{type(e).__name__}:{e}", 0, -1)
                results.append(r)
                log.write("\t".join(map(str, (*r, attempt))) + "\n")
                log.flush()
                print("\t".join(map(str, r)), flush=True)
        todo = [r[0] for r in results if r[1] != "ok" and r[0] != "?"]
    print(f"done; failed: {todo}")


if __name__ == "__main__":
    main()
