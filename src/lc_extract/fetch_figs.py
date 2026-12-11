"""从 PMC 开放数据桶（NCBI 官方批量渠道，AWS Open Data：pmc-oa-opendata）下载任务清单里的原图。

用法：python3 -I src/lc_extract/fetch_figs.py <tasks.json> <out_dir> <manifest.tsv>
每篇取最新版本目录（PMCxxxx.N/），按 XML 里 graphic 的文件名（或去掉扩展名后的主干）匹配。
"""
import json, os, re, sys, time, urllib.request, urllib.parse, xml.etree.ElementTree as ET

BASE = "https://pmc-oa-opendata.s3.amazonaws.com/"
UA = {"User-Agent": "lc-dataset-builder/0.1 (research data extraction)"}


def get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def list_keys(pmcid):
    q = urllib.parse.urlencode({"list-type": "2", "prefix": f"{pmcid}."})
    root = ET.fromstring(get(f"{BASE}?{q}"))
    ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
    return [(c.find("s:Key", ns).text, int(c.find("s:Size", ns).text)) for c in root.findall("s:Contents", ns)]


def main():
    tasks_p, out_dir, man_p = sys.argv[1:4]
    tasks = json.load(open(tasks_p, encoding="utf-8"))["tasks"]
    want = {}
    for t in tasks:
        want.setdefault((t["pmid"], t["pmcid"]), set()).update(t["graphics"])
    rows = []
    for (pmid, pmcid), hrefs in want.items():
        try:
            keys = list_keys(pmcid)
        except Exception as e:
            rows += [[pmid, pmcid, h, "", 0, f"list_error:{e}"] for h in hrefs]
            continue
        vers = sorted({int(re.match(rf"{pmcid}\.(\d+)/", k).group(1)) for k, _ in keys if re.match(rf"{pmcid}\.(\d+)/", k)})
        if not vers:
            rows += [[pmid, pmcid, h, "", 0, "not_in_bucket"] for h in hrefs]
            continue
        v = vers[-1]
        files = {k.split("/", 1)[1]: (k, s) for k, s in keys if k.startswith(f"{pmcid}.{v}/")}
        stems = {}
        for name, ks in files.items():
            stems.setdefault(os.path.splitext(name)[0], []).append((name, ks))
        os.makedirs(os.path.join(out_dir, pmid), exist_ok=True)
        for h in sorted(hrefs):
            hit = files.get(h)
            if not hit:
                cands = stems.get(os.path.splitext(h)[0], []) or stems.get(h, [])
                cands = sorted(cands, key=lambda x: (not x[0].lower().endswith((".jpg", ".png", ".gif")), x[0]))
                hit = cands[0][1] if cands else None
            if not hit:
                rows.append([pmid, pmcid, h, "", 0, "no_match"])
                continue
            key, size = hit
            dst = os.path.join(out_dir, pmid, os.path.basename(key))
            if not os.path.exists(dst) or os.path.getsize(dst) != size:
                data = get(BASE + urllib.parse.quote(key))
                open(dst, "wb").write(data)
                time.sleep(0.2)
            rows.append([pmid, pmcid, h, key, size, "ok"])
    with open(man_p, "w", encoding="utf-8") as f:
        f.write("pmid\tpmcid\thref\tkey\tbytes\tstatus\n")
        for r in rows:
            f.write("\t".join(map(str, r)) + "\n")
    ok = [r for r in rows if r[5] == "ok"]
    print(f"{len(ok)}/{len(rows)} figures ok, {sum(r[4] for r in ok)/1e6:.1f} MB; "
          f"not ok: {[(r[0], r[2], r[5]) for r in rows if r[5] != 'ok']}")


if __name__ == "__main__":
    main()
