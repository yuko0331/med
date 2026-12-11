You are extracting structured formulation data from ONE research article about lyotropic liquid crystalline (LLC) drug delivery systems: bulk gels, in situ forming precursors, depots, matrices, suppositories, films. The output feeds a machine-learning dataset that predicts drug release from formulation composition, with phase structure and rheology as intermediate variables.

The article is given below as Markdown converted from PMC JATS XML. Tables appear after a `[TABLE]` line as tab-separated rows; figure captions appear after `[FIGURE]`. You cannot see the figure images.

Do not use any tools, do not create or edit files. Answer directly with ONLY one JSON object: no Markdown fences, no commentary before or after.

## Rules

1. Copy numbers and units exactly as reported. Do NOT convert units, normalise compositions, or compute anything (no sums, ratios, averages, or days-to-hours). Put the original unit in the unit field.
2. Every extracted item carries `src`: where it is reported, e.g. "Table 2", "Fig 3B caption", "Section 3.3 text".
3. Release values: record only values explicitly stated in the text or tables. Never read values off figures. If release curves exist only in figures, list each such figure in `digitize` with what it shows (number of curves, time span).
4. Inequalities and approximations: `op` is "=" (exact), "≈" (about/approximately), "<", ">", "≤", "≥", or "between" (then use `pct` and `pct_hi`). Example: "more than 50% of drug remained after 7 days" → `{"t_raw": 7, "t_unit": "day", "op": "<", "pct": 50}`.
5. Every label used in phase / rheology / release / permeation / invivo must match a label in `formulations`. Controls that are not LC formulations (free drug solution, marketed product) may appear only in invivo or release with `is_control: true` or in `flags`.
6. One formulation = one distinct composition; any change in any component or amount is a new formulation. Include every composition listed in tables, including blank (drug-free) ones and ones that were screened out. Use the article's own labels; if none, make short labels such as "GMO70_W30".
7. `comp` holds numeric amounts on the basis stated in `comp_unit`. Components given in another unit or basis go to `extra` as strings (e.g. `"ethanol": "50 µL per 100 mg lipid"`). Name components as in the article (e.g. "GMO", "SPC", "phytantriol", "ethanol", "water", "Tween 80"). Put the drug in `comp` only if the article lists it in the same composition table.
8. If a value is not reported, use null. Never fill in typical values.
9. If the article is not about a lyotropic LC formulation (e.g. thermotropic LC, membrane biophysics, a review, only nanoparticle dispersions with no bulk phase), set `relevance.is_lc_formulation` to false or set `dosage_state` accordingly, give the reason, and still extract what fits.
10. Text fields short (at most 25 words). English only.

## Output schema

```
{
  "pmid": str, "pmcid": str, "doi": str|null, "year": int|null, "journal": str|null,
  "relevance": {"is_lc_formulation": bool,
                "dosage_state": "bulk_precursor"|"bulk_gel"|"matrix_or_solid"|"dispersion"|"mixed"|"other",
                "reason": str},
  "system": str,
  "route": {"intended": str|null, "in_vivo": str|null},
  "drugs": [{"name": str, "salt_form": str|null, "loading_raw": str|null, "src": str}],
  "comp_unit": str,
  "formulations": [{"label": str, "comp": {str: number}, "extra": {str: str}, "drug_loaded": bool,
                    "note": str|null, "src": str}],
  "phase": [{"label": str, "state": str, "temp_raw": str|null, "with_drug": bool|null,
             "phase": str, "spacing_value": number|null, "spacing_unit": str|null,
             "spacing_type": "d_spacing"|"lattice_parameter"|null, "method": str, "src": str}],
  "phase_diagrams": [{"what": str, "src": str}],
  "rheology": [{"label": str, "sample": "precursor"|"gel"|"dispersion"|"other",
                "test": "viscosity"|"G_prime"|"G_double_prime"|"complex_viscosity"|"injection_force"|"syringeable"|"gelation_time"|"other",
                "value": number|str, "sd": number|null, "unit": str, "cond": str, "src": str}],
  "release": [{"test": str, "labels": [str],
               "apparatus": "dialysis_bag"|"membraneless"|"franz_cell"|"USP_basket"|"USP_paddle"|"flow_through"|"other",
               "mwco_kda": number|null, "sample": str|null, "medium": str, "medium_ph": number|null,
               "volume_ml": number|null, "temp_c": number|null, "agitation": str|null, "replacement": str|null,
               "duration_raw": str|null, "sampling_raw": str|null, "figure": str|null,
               "points": [{"label": str, "t_raw": number, "t_unit": "min"|"h"|"day"|"week", "op": str,
                           "pct": number, "pct_hi": number|null, "sd": number|null, "src": str}],
               "kinetics": [{"label": str, "model": str, "params": str, "src": str}]}],
  "permeation": [{"label": str, "membrane": str, "metric": str, "value": number|str, "sd": number|null,
                  "unit": str, "src": str}],
  "invivo": [{"label": str, "is_control": bool, "species": str|null, "route": str|null, "dose_raw": str|null,
              "sampling_raw": str|null, "metrics": [{"name": str, "value": number|str, "sd": number|null, "unit": str}],
              "note": str|null, "src": str}],
  "digitize": [str],
  "flags": [str]
}
```

Field notes:
- `phase.state`: when and how the phase was measured, e.g. "precursor before hydration", "excess PBS 4 h", "water content 30 wt%", "after 24 h in water".
- `phase.phase`: one of L2, Lalpha, H2, Pn3m, Im3m, Ia3d, Fd3m, Pm3n, micellar cubic, sponge, isotropic, or a mixture such as "H2+Pn3m". PLM-only "dark/isotropic" observations are "isotropic (PLM)" unless the article confirms cubic by SAXS.
- `spacing_type`: "d_spacing" for Bragg d of a peak; "lattice_parameter" for unit-cell a.
- `release.points.pct`: cumulative % of loaded drug released (as reported).
- `permeation`: skin or mucosal permeation results (flux, cumulative permeated amount, lag time, retention).
- `flags`: anything a data curator must know (questionable values, unclear units, salt form issues, non-physiological release medium, label mapping you inferred).
