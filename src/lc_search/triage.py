"""全途径检索结果的规则分诊 v2（只看标题+摘要）
v1 抽查发现候选里约 4 成是膜生物物理（磷脂 gel→liquid-crystalline 相变）和材料学（显示器、LC 弹性体），
v2 改为必须有明确的"制剂 / 递送"语境，并单独排出这两类噪声。
用法：python3 -I triage_wide2.py records.json out.json
"""
import json, re, sys
from collections import Counter

recs = json.load(open(sys.argv[1]))
I = re.I

LC = re.compile(r"liquid[- ]crystal|lyotropic|cubic phase|bicontinuous|hexagonal (phase|mesophase|liquid)|"
                r"(reverse|reversed|inverse|inverted) hexagonal|mesophase|non-?lamellar|fluidcrystal|"
                r"micellar cubic|sponge phase|\bLLCs?\b|\bLCFS\b|cubosome|hexosome|\bH\(II\)|\bHII\b|"
                r"Pn3m|Im3m|Fd3m|Ia3d", I)
# 制剂 / 递送语境（v1 的 protein、peptide、oral 等泛词会把膜生物物理拉进来，去掉）
DD = re.compile(r"drug|deliver|formulat|releas|depot|inject|topical|transdermal|vaccin|encapsulat|"
                r"loaded|loading|permeat|ointment|mucoadhes|bioadhes|pharmaceutic|dosage form|active ingredient", I)
RELEASE = re.compile(r"releas|permeat|pharmacokinetic|plasma (concentration|level)|bioavailab|sustain|prolong|"
                     r"long-acting|retention|diffusion coefficient|dissolution", I)
DISP = re.compile(r"cubosom|hexosom|nanopartic|nano-partic|nanocarrier|nanodispers|dispersion|nanoemulsion|"
                  r"vesicle|liposom|spongosom|\bLNPs?\b|micelle|\bLCNPs?\b|nanoformulation|nanosystem|"
                  r"colloidal particle|lipid particle", I)
BULK = re.compile(r"\bgels?\b|gel-like|gelling|gelation|depot|in[- ]situ|implant|injectable|precursor|"
                  r"pre-?formulation|\bmatri(x|ces)\b|\bbulk\b|semi-?solid|ointment|cream|film|"
                  r"solvent exchange|water uptake|swelling|liquid crystal(line)? (gel|system|formulation|phase)|"
                  r"cubic gel|hexagonal gel|mesophase gel", I)
MATERIALS = re.compile(r"liquid crystal display|\bLCDs?\b|electro-?optic|elastomer|thermotropic|nematic|smectic|cholesteric|"
                       r"liquid crystal polymer|photoalign|quantum dot|mesoporous|semiconductor|photonic|"
                       r"optical device|birefringent film|liquid crystal on silicon", I)
MEMBRANE = re.compile(r"gel[- ]to[- ]liquid|gel-liquid crystalline|main (phase )?transition|chain melting|"
                      r"membrane fluidity|membrane protein|bilayer (thickness|fluidity)|erythrocyte|"
                      r"lipid raft|crystallization of membrane|in meso crystalli", I)
PHASEY = re.compile(r"phase diagram|phase behaviou?r|SAXS|small[- ]angle|x-ray|scattering|phase transition|"
                    r"lattice parameter", I)

ROUTES = {
    "sc": r"subcutaneous|subcutaneously|\bs\.c\.|sub-cutaneous|subcutis",
    "im": r"intramuscular|intra-muscular|\bi\.m\.",
    "intra_articular": r"intra-?articular|osteoarthrit|synovi",
    "periodontal_dental": r"periodont|dental|\bteeth|\btooth|gingiv|\boral cavity|endodont|root canal",
    "ocular": r"ocular|ophthalm|\beyes?\b|intravitreal|cornea|conjunctiv|glaucoma|uveitis",
    "topical_transdermal": r"topical|transdermal|(?<!sub)cutaneous|\bdermal|\bskin\b|psoria|dermat|wound",
    "vaginal": r"vagina|intravaginal",
    "buccal_mucosal": r"buccal|mucoadhes|sublingual|oral mucos|mucosal",
    "nasal": r"\bnasal|intranasal|nose-to-brain",
    "oral_gi": r"\boral(ly)? (administration|delivery|bioavailab|absorption|dose|dosing|route)|peroral|"
               r"gastro|intestin|\bcolon",
    "rectal": r"rectal|suppositor|enema",
    "local_injection": r"intratumou?ral|peritumou?ral|perineural|nerve block|intracerebral|intrathecal|"
                       r"intraperitoneal|post-?surgical|postoperative|surgical site|bone defect|infiltration|"
                       r"periarticular",
    "iv": r"intravenous|\bi\.v\.",
}
ROUTES = {k: re.compile(v, I) for k, v in ROUTES.items()}
AMPH = re.compile(r"monoolein|mono-?olein|monooleate|mono-oleate|\bGMO\b|monoglycerid|monoacylglycerol|phytantriol|"
                  r"dioleate|diolein|\bGDO\b|sorbitan|\bSpan\b|phosphatidylcholine|lecithin|phospholipid|"
                  r"monolinole|tocopher|oleic acid|fatty acid|lipid|amphiphil|surfactant|Myverol|Rylo|Brij|"
                  r"polyoxyethylene|poloxamer|pluronic|glycerate|ascorbyl palmitate|LCFS|FluidCrystal|"
                  r"Tween|polysorbate|cetyl|stearyl|glyceryl|glycerol mono", I)
REVIEW_T = re.compile(r"\breview\b|overview|perspective|state of the art|recent advances|progress in", I)


def form_of(t, ab):
    disp_t, bulk_t = bool(DISP.search(t)), bool(BULK.search(t))
    nd, nb = len(DISP.findall(ab)), len(BULK.findall(ab))
    if disp_t and not bulk_t:
        return "dispersion"
    if bulk_t and not disp_t:
        return "bulk"
    if nb and not nd:
        return "bulk"
    if nd and not nb:
        return "dispersion"
    return "unclear" if not (nb or nd) else "both"


out = []
for r in recs:
    t, ab = r["title"], r["abstract"]
    txt = t + " " + ab
    pt = " ".join(r["pub_types"])
    lc, dd, rel = bool(LC.search(txt)), bool(DD.search(txt)), bool(RELEASE.search(txt))
    form = form_of(t, ab)
    routes = [k for k, rx in ROUTES.items() if rx.search(txt)]
    if not ab:
        bucket = "no_abstract"
    elif re.search(r"Review|Meta-Analysis", pt) or REVIEW_T.search(t):
        bucket = "review"
    elif re.search(r"Clinical Trial|Randomized Controlled", pt) or ("Q5_brand" in r["queries"] and not lc):
        bucket = "clinical"
    elif not lc:
        bucket = "noise_no_lc"
    elif MATERIALS.search(txt) and not re.search(r"lyotropic|monoolein|phytantriol|lipid|lecithin|phospholipid", txt, I):
        bucket = "noise_materials"
    elif not dd:
        bucket = "phase_or_membrane" if PHASEY.search(txt) or MEMBRANE.search(txt) else "noise_other"
    elif MEMBRANE.search(txt) and not re.search(r"drug deliver|drug release|controlled release|sustained", txt, I):
        bucket = "noise_membrane"
    elif form == "dispersion":
        bucket = "dispersion"
    elif rel:
        bucket = "candidate_release"
    else:
        bucket = "lc_formulation_no_release"
    out.append({**{k: r[k] for k in ("pmid", "title", "journal", "year", "doi", "queries", "pub_types")},
                "form": form, "release_signal": rel, "amphiphile": bool(AMPH.search(txt)), "routes": routes, "bucket": bucket, "abstract": ab})

json.dump(out, open(sys.argv[2], "w"), ensure_ascii=False)
c = Counter(x["bucket"] for x in out)
for k, v in c.most_common():
    print(f"{k:28s}{v}")
cand = [x for x in out if x["bucket"] == "candidate_release"]
print("candidate form:", dict(Counter(x["form"] for x in cand)))
print("candidate routes:", Counter(rt for x in cand for rt in x["routes"]).most_common())
print("candidate no route:", sum(1 for x in cand if not x["routes"]))
