"""生成扒图人工核对页：每张图并排放两个模型的叠加图，附逐条一致性统计。有冲突的排在前面。

用法：python3 -I src/lc_extract/fig_review.py <fig_merged.json> <tasks.json> <overlay_dir> [--out review.html]
页面和叠加图放在同一个文件夹（叠加图用相对路径引用），用浏览器直接打开即可。
叠加图怎么看：
  红色十字 = 模型读到的坐标刻度（应落在原图刻度上）
  圆圈 = 模型看到的数据点位置；叉 = 按读数换算回去的位置（两者应重合，并落在原图数据点上）
  彩色多边形 = 模型画的相区；彩色小圈 = 图上的实测组成点，颜色代表相态
"""
import argparse, html, json, os

CSS = """
body{font:14px/1.5 -apple-system,'PingFang SC',sans-serif;margin:24px;color:#222;max-width:1500px}
h1{font-size:20px}h2{font-size:16px;margin:28px 0 4px;border-top:1px solid #ddd;padding-top:16px}
.cap{color:#555;font-size:13px;margin:2px 0 8px}.row{display:flex;gap:12px;flex-wrap:wrap}
.row figure{margin:0;flex:1 1 600px}.row img{width:100%;border:1px solid #ccc}
figcaption{font-size:12px;color:#666}table{border-collapse:collapse;font-size:12px;margin:6px 0}
td,th{border:1px solid #ddd;padding:2px 6px;text-align:left}th{background:#f4f4f4}
.bad{color:#b00020;font-weight:600}.ok{color:#1b7f3b}.tag{display:inline-block;padding:0 6px;border-radius:8px;
background:#eee;font-size:12px;margin-right:4px}.legend{background:#f8f8f8;padding:8px 12px;border-radius:6px;font-size:13px}
"""


def esc(x):
    return html.escape(str(x if x is not None else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("merged")
    ap.add_argument("tasks")
    ap.add_argument("overlay_dir")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    M = json.load(open(a.merged, encoding="utf-8"))
    T = {t["task_id"]: t for t in json.load(open(a.tasks, encoding="utf-8"))["tasks"]}
    items = []
    for t in M["tasks"]:
        rows, n_bad = [], 0
        for pan in t["panels"]:
            if "series" in pan:
                for se in pan["series"]:
                    c = {"both": 0, "conflict": 0, "single": 0}
                    sc = 0
                    for p in se["points"]:
                        c["both" if p["conf"] == "both" else "conflict" if p["conf"] == "conflict" else "single"] += 1
                        sc += bool(p.get("selfcheck_fail"))
                    n_bad += c["conflict"] + c["single"] + sc
                    rows.append(f"<tr><td>{esc(pan.get('panel'))}</td><td>{esc(pan.get('kind'))}</td>"
                                f"<td>{esc(se.get('label') or se.get('legend'))}</td><td>{esc(se.get('match'))}</td>"
                                f"<td class=ok>{c['both']}</td><td class={'bad' if c['conflict'] else ''}>{c['conflict']}</td>"
                                f"<td class={'bad' if c['single'] else ''}>{c['single']}</td><td class={'bad' if sc else ''}>{sc}</td>"
                                f"<td>{esc(pan.get('y_unit'))}</td></tr>")
            elif "grid" in pan:
                st = pan.get("stats") or {}
                n_bad += st.get("conflict", 0) + st.get("single", 0)
                rows.append(f"<tr><td>{esc(pan.get('panel'))}</td><td>phase ({esc(pan.get('type'))})</td>"
                            f"<td colspan=2>相区 codex {len(pan['regions']['codex'])} / agy {len(pan['regions']['agy'])}；"
                            f"实测点 {len(pan.get('marks') or [])}</td><td class=ok>{st.get('both', 0)}</td>"
                            f"<td class={'bad' if st.get('conflict') else ''}>{st.get('conflict', 0)}</td>"
                            f"<td class={'bad' if st.get('single') else ''}>{st.get('single', 0)}</td><td></td><td>网格点</td></tr>")
        items.append((n_bad, t, rows))
    items.sort(key=lambda x: -x[0])
    out = a.out or os.path.join(a.overlay_dir, "review.html")
    parts = [f"<!doctype html><meta charset=utf-8><title>扒图核对</title><style>{CSS}</style>",
             f"<h1>扒图人工核对（{len(items)} 张图，问题多的在前）</h1>",
             "<div class=legend>红色十字 = 模型读到的坐标刻度，应落在原图刻度上。圆圈 = 模型看到的点位置；叉 = 按读数换算回去的位置，"
             "两者应重合并落在原图数据点上。彩色多边形 = 相区；彩色小圈 = 实测组成点，颜色代表相态（见图上方图例）。"
             "表格：both = 两模型一致，conflict = 不一致，single = 只有一个模型读到，自洽失败 = 像素位置和读数对不上。</div>"]
    for n_bad, t, rows in items:
        tk = T.get(t["task_id"], {})
        parts.append(f"<h2>{esc(t['task_id'])} <span class=tag>{esc(tk.get('label'))}</span>"
                     f"{'<span class=tag>需看 ' + str(n_bad) + '</span>' if n_bad else '<span class=tag>全部一致</span>'}</h2>")
        parts.append(f"<div class=cap>PMID {esc(tk.get('pmid'))} · {esc(tk.get('pmcid'))} · {esc(tk.get('caption'))[:600]}</div>")
        figs = []
        for m in ("codex", "agy"):
            f = f"{t['task_id']}.{m}.jpg"
            if os.path.exists(os.path.join(a.overlay_dir, f)):
                figs.append(f"<figure><img src='{esc(f)}' loading=lazy><figcaption>{m}</figcaption></figure>")
        parts.append("<div class=row>" + "".join(figs) + "</div>")
        parts.append("<table><tr><th>面板</th><th>类型</th><th>曲线 / 相图</th><th>配对</th><th>both</th><th>conflict</th>"
                     "<th>single</th><th>自洽失败</th><th>单位</th></tr>" + "".join(rows) + "</table>")
    open(out, "w", encoding="utf-8").write("\n".join(parts))
    print(f"review page: {out} ({len(items)} figures)")


if __name__ == "__main__":
    main()
