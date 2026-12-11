"""用外部模型做题录（标题+摘要）初筛：分批喂给 codex（GPT-6.2 Astra），收 JSON 判定。

用法：python3 -I src/lc_search/screen_llm.py <records.json> <out_dir> --task phase [--batch 60] [--jobs 3]
输出：<out_dir>/batch_XXX.json（每批原样判定）与 <out_dir>/decisions.json（合并）。
判定只是 AI 初筛，放量前要按 docs/AI辅助筛选与提取.md §3 做人工校准。
"""
import argparse, json, os, re, subprocess, tempfile, time
from concurrent.futures import ThreadPoolExecutor

TASKS = {
    "phase": """You are screening PubMed records (title + abstract) for a dataset of COMPOSITION -> PHASE STRUCTURE data
of lyotropic liquid crystalline (LLC) systems relevant to drug delivery (monoolein/GMO, phytantriol, glycerol dioleate,
SPC/GDO, monolinolein, glycerates, other lipids or surfactants forming cubic, hexagonal, lamellar, L2, sponge phases).
We want records likely to report phases identified (by SAXS, PLM, cryo-TEM, NMR, DSC) across compositions, water contents,
temperatures, additives or drugs: phase diagrams, composition series, additive effects.

For each record give one code:
  Y  experimental phase identification across compositions/conditions of a bulk LLC system (gel, mesophase, precursor + water)
  D  same, but only for dispersed particles (cubosomes, hexosomes, nanoparticles), no bulk phase data
  S  simulation / theory only
  N  not useful (in meso crystallization of membrane proteins, food fat crystals, polymer or thermotropic LC,
     membrane biophysics of phospholipid bilayers without non-lamellar phases, unrelated)
Also give: "system" (short, e.g. "GMO/water/oleic acid"), "vars" (what was varied, e.g. "water, temperature"),
"drug" (true if a drug or active is included), "why" (at most 12 words).

Return ONLY a JSON array, one object per record, in the same order:
[{"pmid": "...", "code": "Y|D|S|N", "system": "...", "vars": "...", "drug": true|false, "why": "..."}]
Do not use tools. No commentary.""",
}


def parse_array(text):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    i, j = t.find("["), t.rfind("]")
    return json.loads(t[i:j + 1])


def run_batch(task, recs, out_path, timeout=1200):
    lines = []
    for r in recs:
        ab = (r.get("abstract") or "")[:1500]
        lines.append(f"PMID {r['pmid']} | {r.get('year')} | {r['title']}\nABSTRACT: {ab}\n")
    prompt = TASKS[task] + "\n\nRECORDS:\n\n" + "\n".join(lines)
    with tempfile.TemporaryDirectory(prefix="lcscreen_") as wd:
        last = os.path.join(wd, "last.txt")
        cmd = ["codex", "exec", "-m", "gpt-6.2-astra", "-c", 'model_reasoning_effort="medium"', "-s", "read-only",
               "--skip-git-repo-check", "--ephemeral", "-C", wd, "-o", last, "-"]
        try:
            subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=wd)
        except subprocess.TimeoutExpired:
            return out_path, "timeout"
        reply = open(last, encoding="utf-8").read() if os.path.exists(last) else ""
    try:
        arr = parse_array(reply)
        json.dump(arr, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return out_path, f"ok:{len(arr)}"
    except Exception as e:
        open(out_path + ".raw.txt", "w", encoding="utf-8").write(reply)
        return out_path, f"parse_fail:{type(e).__name__}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("records")
    ap.add_argument("out_dir")
    ap.add_argument("--task", default="phase", choices=list(TASKS))
    ap.add_argument("--batch", type=int, default=60)
    ap.add_argument("--jobs", type=int, default=3)
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    recs = json.load(open(a.records, encoding="utf-8"))
    batches = [recs[i:i + a.batch] for i in range(0, len(recs), a.batch)]
    todo = [(k, b) for k, b in enumerate(batches) if not os.path.exists(os.path.join(a.out_dir, f"batch_{k:03d}.json"))]
    for attempt in range(2):
        with ThreadPoolExecutor(max_workers=a.jobs) as ex:
            res = list(ex.map(lambda kb: run_batch(a.task, kb[1], os.path.join(a.out_dir, f"batch_{kb[0]:03d}.json")), todo))
        for r in res:
            print(*r, flush=True)
        todo = [(k, b) for k, b in enumerate(batches) if not os.path.exists(os.path.join(a.out_dir, f"batch_{k:03d}.json"))]
        if not todo:
            break
    allx = []
    for k in range(len(batches)):
        p = os.path.join(a.out_dir, f"batch_{k:03d}.json")
        if os.path.exists(p):
            allx.extend(json.load(open(p, encoding="utf-8")))
    json.dump(allx, open(os.path.join(a.out_dir, "decisions.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"decisions: {len(allx)} / {len(recs)}; missing batches: {[k for k, _ in todo]}")


if __name__ == "__main__":
    main()
