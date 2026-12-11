"""比对两份提取结果（模型 vs 模型，或模型 vs 人工/试点参考），逐字段算一致率并列出分歧。

用法：
  python3 -I src/lc_extract/compare.py A_dir B_dir [--ids ids.txt] [--ref-v0 data/raw/extraction/lc_pilot_v0.json] [--out report.json]
  A_dir / B_dir：每篇一个 <pmid>.json（v1 格式）。给了 --ref-v0 时，A 用试点 v0 里的同名文献代替 A_dir。
比的五块：处方组成、相态、释放点、体内指标、流变。标签先做宽松归一（大小写、空格、下划线等），
标签对不上时再按组成匹配。数值相对误差 ≤1% 算一致。
"""
import argparse, json, os, re, sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aliases import manual_for  # noqa: E402

UNIT_H = {"min": 1 / 60, "h": 1, "hr": 1, "hour": 1, "day": 24, "d": 24, "week": 168, "wk": 168}
SYN = {
    "glycerylmonooleate": "gmo", "glycerolmonooleate": "gmo", "monoolein": "gmo", "gmo": "gmo", "myverol1899": "gmo",
    "soybeanphosphatidylcholine": "spc", "soyphosphatidylcholine": "spc", "spc": "spc", "soyabeanphosphatidylcholine": "spc",
    "phosphatidylcholine": "pc", "pc": "pc", "lecithin": "lecithin", "soybeanlecithin": "lecithin",
    "glyceroldioleate": "gdo", "glyceryldioleate": "gdo", "gdo": "gdo", "diolein": "gdo",
    "ethanol": "ethanol", "etoh": "ethanol", "absoluteethanol": "ethanol", "ethanol96": "ethanol",
    "water": "water", "h2o": "water", "purifiedwater": "water", "distilledwater": "water",
    "phytantriol": "phytantriol", "pt": "phytantriol",
    "vitamineacetate": "vitea", "vitea": "vitea", "tocopherylacetate": "vitea", "tocopherolacetate": "vitea",
    "propyleneglycol": "pg", "pg": "pg", "tween80": "tween80", "polysorbate80": "tween80",
    "span85": "span85", "sorbitantrioleate": "span85", "span80": "span80", "sorbitanmonooleate": "span80",
    "poloxamer407": "f127", "pluronicf127": "f127", "f127": "f127", "pluronicf127": "f127",
    "cornoil": "cornoil", "co": "cornoil", "glycerolmonolinoleate": "gml", "glycerylmonolinoleate": "gml",
}


def nlabel(s):
    return re.sub(r"[^a-z0-9:.+]", "", str(s).lower())


def ncomp(s):
    k = re.sub(r"[^a-z0-9]", "", str(s).lower().replace("®", ""))
    return SYN.get(k, k)


def nphase(s):
    s = str(s).lower()
    if re.search(r"无双折射|non-?birefring|no birefring|dark field", s) and not re.search(
            r"pn3m|im3m|ia3d|fd3m|cubic|hexagonal|h2|hii|lamellar|lalpha|lα|l2", s):
        return "isotropic"
    s = re.sub(r"\(.*?\)", "", s)
    parts = re.split(r"\+|/| and ", s)
    out = []
    for p in parts:
        p = re.sub(r"[^a-z0-9α]", "", p)
        if not p:
            continue
        if p in ("hii", "h2", "hexagonal", "reversedhexagonal", "inversehexagonal", "reversehexagonal", "invertedhexagonal"):
            p = "h2"
        elif p in ("lα", "lalpha", "la", "lamellar"):
            p = "la"
        elif p.startswith("isotropic"):
            p = "isotropic"
        out.append(p)
    return "+".join(sorted(set(out)))


ISO_OK = {"isotropic", "l2", "pn3m", "im3m", "ia3d", "fd3m", "pm3n", "cubic", "micellarcubic", "bicontinuouscubic"}


def phase_compatible(x, y):
    """x、y 是 nphase 后的字符串集合。有交集，或一边只有 isotropic 而另一边含 L2/立方相，都算相容。"""
    xs = set().union(*[set(v.split("+")) for v in x]) if x else set()
    ys = set().union(*[set(v.split("+")) for v in y]) if y else set()
    if xs & ys:
        return True
    if xs == {"isotropic"} and ys & ISO_OK or ys == {"isotropic"} and xs & ISO_OK:
        return True
    return False


def nmetric(s):
    s = str(s).lower().replace("½", "1/2").replace("₀", "0")
    s = re.sub(r"days?", "d", s)
    s = re.sub(r"hours?|hrs?", "h", s)
    s = re.sub(r"[^a-z0-9/]", "", s)
    return {"t1/2": "thalf", "halflife": "thalf", "t12": "thalf", "elimhalflife": "thalf"}.get(s, s)


def nyesno(v):
    v = str(v).lower()
    if re.search(r"^no$|not inject|not syring|difficult|could not|cannot|unable|fail", v):
        return "no"
    if re.search(r"^yes$|injectable|syringeable|passed|easy", v):
        return "yes"
    return v


QUAL = [("shearthinning", r"shear[- ]?thinning|pseudoplastic"), ("newtonian", r"newtonian"),
        ("negthixo", r"negative thixotrop|anti-?thixotrop|rheopect"), ("thixotropic", r"(?<!negative )thixotrop"),
        ("elastic", r"g['′] ?> ?g['″\"]{1,2}|g'?\s*>\s*g''|elastic|solid-like|gel-like"),
        ("viscous", r"g['″\"]{1,2} ?> ?g['′]|g''\s*>\s*g'|viscous|liquid-like"),
        ("yes", r"passed|passable|smooth extrusion|injectable|syringeable|easily"), ("no", r"not inject|not syring|difficult|clog")]


def qual_tokens(v):
    t = str(v).lower()
    return {k for k, rx in QUAL if re.search(rx, t)}


def num(x):
    """数值；字符串取第一个数（"392 ± 20" → 392）。"""
    try:
        return float(x)
    except Exception:
        t = str(x).replace(",", "").translate(str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-"))
        m = re.search(r"(-?\d+(?:\.\d+)?)\s*[×x*]\s*10\^?\s*(-?\d+)", t)
        if m:
            return float(m.group(1)) * 10 ** int(m.group(2))
        m = re.search(r"-?\d+(?:\.\d+)?", t)
        return float(m.group(0)) if m else None


def same_comp(ca, cb):
    """组成一致：同名同值；或组分名不同但数值多重集合完全相同（只是叫法不同）。"""
    if set(ca) == set(cb) and all(same(ca[k], cb[k]) for k in ca):
        return "both"
    va = sorted(v for v in (num(x) for x in ca.values()) if v is not None)
    vb = sorted(v for v in (num(x) for x in cb.values()) if v is not None)
    if va and len(va) == len(vb) and all(same(x, y) for x, y in zip(va, vb)):
        return "naming"
    return None


def same(a, b):
    a, b = num(a), num(b)
    if a is None or b is None:
        return False
    return abs(a - b) <= max(1e-9, 0.01 * max(abs(a), abs(b)))


def t_hours(p):
    if p.get("t_h") is not None:
        return float(p["t_h"])
    u = str(p.get("t_unit", "h")).lower().rstrip("s")
    return float(p["t_raw"]) * UNIT_H.get(u, 1)


def from_v0(paper):
    """把试点 v0 结构转成和 v1 一样的键，便于比较。"""
    d = dict(paper)
    d["phase"] = [{**x, "spacing_value": x.get("spacing_nm")} for x in paper.get("phase", [])]
    return d


def index(d):
    idx = {"form": {}, "dl": {}, "raw": {}, "phase": defaultdict(set), "rel": {}, "inv": {}, "rheo": {}}
    for f in d.get("formulations", []):
        idx["form"][nlabel(f["label"])] = {ncomp(k): v for k, v in (f.get("comp") or {}).items()}
        idx["dl"][nlabel(f["label"])] = f.get("drug_loaded")
        idx["raw"][nlabel(f["label"])] = f["label"]
    for x in d.get("phase", []):
        wd = x.get("with_drug")
        wd = "y" if wd is True else ("n" if wd is False else "na")
        idx["phase"][(nlabel(x["label"]), wd)].add(nphase(x.get("phase", "")))
    for t in d.get("release", []):
        for p in t.get("points", []):
            try:
                idx["rel"][(nlabel(p["label"]), round(t_hours(p), 2))] = (p.get("op"), p.get("pct"), p.get("pct_hi"))
            except Exception:
                pass
    for g in d.get("invivo", []):
        for m in g.get("metrics", []):
            idx["inv"][(nlabel(g["label"]), nmetric(m["name"]))] = m.get("value")
    for r in d.get("rheology", []):
        idx["rheo"][(nlabel(r["label"]), str(r.get("test")), str(r.get("sample")))] = r.get("value")
    return idx


SUFFIX = re.compile(r"(loaded|blank|unloaded|empty|drug|t1|ta1|tα1|cur|pip|la|rop)$")


def ltoks(lbl):
    """标签词元（不计顺序和分隔符）：MO_DPH_bulk = MO_bulk_DPH，"blank +Na-DFC" = blank_Na-DFC。"""
    t = re.findall(r"[a-z]+|\d+(?:\.\d+)?", str(lbl).lower().replace("⋅", ".").replace("α", "a").replace("β", "b"))
    return frozenset(x.rstrip("0").rstrip(".") if re.fullmatch(r"\d+\.\d+", x) else x for x in t)


def comp_values(c):
    """组成里的数值（排序后），组分叫法不同时用来比：MO=53 / glycerol monooleate=53。"""
    v = [num(x) for x in (c or {}).values()]
    return tuple(sorted(round(x, 3) for x in v if x is not None))


def label_map(A, B, manual=None):
    """A 标签 → B 标签（同一篇文献内），依次试：
    1. 归一化标签相同；
    2. 组成完全一致；
    3. 去掉常见载药后缀后相同；
    4. 标签词元相同，只是顺序 / 分隔符不同；
    5. 组成数值相同（≥ 2 个数，组分叫法可以不同）、载药与否相同、标签里的数字相同；
    6. aliases.MANUAL_ALIAS 里人工核过的别名（manual：{A 原始标签: B 原始标签}）。
    规则 2–5 只在两边互为唯一最佳候选时才配：候选多于一个时依次按载药与否、去后缀同名、词元重合度收窄，
    仍不唯一就不配（以前取第一个，而候选来自集合、顺序随机，同组成的空白处方会被随便配给别人）。"""
    ra, rb = A.get("raw", {}), B.get("raw", {})
    m = {la: la for la in A["form"] if la in B["form"]}
    unB = set(B["form"]) - set(A["form"])

    def narrow(x, cands, X, Y, rx, ry):
        """x（属于 X 一侧）的候选 cands（属于 Y 一侧）里挑唯一最佳；挑不出返回 None。"""
        cands = sorted(cands)
        if len(cands) > 1:
            cands = [c for c in cands if Y["dl"].get(c) == X["dl"].get(x)] or cands
        if len(cands) > 1:
            cands = [c for c in cands if SUFFIX.sub("", c) == SUFFIX.sub("", x)] or cands
        if len(cands) > 1:
            tx = ltoks(rx.get(x, x))
            sc = {c: len(tx & ltoks(ry.get(c, c))) / max(1, len(tx | ltoks(ry.get(c, c)))) for c in cands}
            best = max(sc.values())
            if best > 0:
                cands = [c for c in cands if sc[c] == best]
        return cands[0] if len(cands) == 1 else None

    def apply(rule):
        """反复配到不再有新配对：前面配掉的候选让剩下的变成唯一。"""
        while True:
            n0 = len(m)
            restA = [la for la in A["form"] if la not in m]
            for la in restA:
                lb = narrow(la, [lb for lb in unB if rule(la, lb)], A, B, ra, rb)
                if lb is None:
                    continue
                back = narrow(lb, [x for x in A["form"] if x not in m and rule(x, lb)], B, A, rb, ra)
                if back == la:
                    m[la] = lb
                    unB.discard(lb)
            if len(m) == n0:
                break

    digits = lambda t: {x for x in ltoks(t) if x[0].isdigit()}
    apply(lambda la, lb: bool(A["form"][la]) and set(A["form"][la]) == set(B["form"][lb])
          and all(same(A["form"][la][k], B["form"][lb][k]) for k in A["form"][la]))
    apply(lambda la, lb: SUFFIX.sub("", lb) == SUFFIX.sub("", la))
    apply(lambda la, lb: bool(ltoks(ra.get(la, la))) and ltoks(ra.get(la, la)) == ltoks(rb.get(lb, lb)))
    apply(lambda la, lb: len(comp_values(A["form"][la])) >= 2 and comp_values(A["form"][la]) == comp_values(B["form"][lb])
          and A["dl"].get(la) == B["dl"].get(lb) and digits(ra.get(la, la)) == digits(rb.get(lb, lb)))
    for a_raw, b_raw in (manual or {}).items():
        la, lb = nlabel(a_raw), nlabel(b_raw)
        if la in A["form"] and lb in unB and la not in m:
            m[la] = lb
            unB.discard(lb)
    return m


def compare(da, db, manual=None):
    A, B = index(da), index(db)
    lm = label_map(A, B, manual)
    res = {}
    # 处方
    matched = [la for la in A["form"] if la in lm]
    comp_ok = [la for la in matched if same_comp(A["form"][la], B["form"][lm[la]])]
    res["form"] = {"A": len(A["form"]), "B": len(B["form"]), "matched": len(matched), "comp_agree": len(comp_ok),
                   "only_A": sorted(set(A["form"]) - set(lm)), "only_B": sorted(set(B["form"]) - set(lm.values())),
                   "comp_conflict": [la for la in matched if la not in comp_ok]}

    # 同组成的标签互为候选：同一处方的空白 / 载药版本常被两边拆分得不一样
    alts = {la: [lb for lb, cb in B["form"].items()
                 if ca and set(ca) == set(cb) and all(same(ca[x], cb[x]) for x in ca)]
            for la, ca in A["form"].items()}

    def kmap(k, b):
        key = (lm.get(k[0], k[0]),) + tuple(k[1:])
        if key not in b:
            for lb in alts.get(k[0], []):
                k2 = (lb,) + tuple(k[1:])
                if k2 in b:
                    return k2
        return key

    def block(name, eq):
        b = B[name]
        a = {kmap(k, b): v for k, v in A[name].items()}
        both = set(a) & set(b)
        agree = [k for k in both if eq(a[k], b[k])]
        return {"A": len(a), "B": len(b), "both": len(both), "agree": len(agree),
                "only_A": sorted(map(str, set(a) - set(b)))[:30], "only_B": sorted(map(str, set(b) - set(a)))[:30],
                "conflict": [(str(k), a[k] if not isinstance(a[k], set) else sorted(a[k]),
                              b[k] if not isinstance(b[k], set) else sorted(b[k])) for k in both if k not in agree][:30]}

    res["phase"] = block("phase", phase_compatible)
    res["release"] = block("rel", lambda x, y: x[0] == y[0] and same(x[1], y[1]))
    res["invivo"] = block("inv", same)
    res["rheology"] = block("rheo", lambda x, y: same(x, y) or nyesno(x) == nyesno(y) or bool(qual_tokens(x) & qual_tokens(y)))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a_dir")
    ap.add_argument("b_dir")
    ap.add_argument("--ids")
    ap.add_argument("--ref-v0")
    ap.add_argument("--out")
    a = ap.parse_args()
    ref = {}
    if a.ref_v0:
        ref = {p["pmid"]: from_v0(p) for p in json.load(open(a.ref_v0, encoding="utf-8"))["papers"]}
    ids = ([l.strip() for l in open(a.ids) if l.strip()] if a.ids else
           sorted(f[:-5] for f in os.listdir(a.b_dir) if f.endswith(".json") and f[:-5].isdigit()))
    report, tot = {}, defaultdict(lambda: defaultdict(int))
    for pmid in ids:
        pb = os.path.join(a.b_dir, f"{pmid}.json")
        if a.ref_v0:
            if pmid not in ref or not os.path.exists(pb):
                continue
            da = ref[pmid]
        else:
            pa = os.path.join(a.a_dir, f"{pmid}.json")
            if not (os.path.exists(pa) and os.path.exists(pb)):
                continue
            da = json.load(open(pa, encoding="utf-8"))
        db = json.load(open(pb, encoding="utf-8"))
        r = compare(da, db, manual_for(pmid))
        report[pmid] = r
        for blk, v in r.items():
            for k in ("A", "B", "matched", "comp_agree", "both", "agree"):
                if k in v:
                    tot[blk][k] += v[k]
    print(f"papers compared: {len(report)}")
    for blk, v in tot.items():
        if blk == "form":
            print(f"  form: A={v['A']} B={v['B']} matched={v['matched']} comp_agree={v['comp_agree']}")
        else:
            print(f"  {blk}: A={v['A']} B={v['B']} both={v['both']} agree={v['agree']}")
    if a.out:
        json.dump({"totals": tot, "papers": report}, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)


if __name__ == "__main__":
    main()
