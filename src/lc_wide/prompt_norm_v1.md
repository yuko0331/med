# Task: normalise formulation compositions to wt% (one article)

You receive, for ONE research article on lyotropic liquid crystal (LLC) drug formulations:

1. `FORMULATIONS`: formulation records already extracted from the article. Each has a `label`, a raw composition
   `comp` with the article's stated basis (`comp_unit`, per-record `basis` if given), `extra` components or loadings,
   `drug_loaded`, a free-text `note`, and the article-level drug information.
2. `RELEASE_TESTS`: the in vitro release tests (formulation labels, sample amount, medium, apparatus).
3. `RELEASE_ONLY_LABELS` (may be empty): labels that appear in release tests but not in the formulation records
   (often controls such as drug solutions). Give their composition too if the article states it.
4. `NON_PERCENT_SERIES` (may be empty): release curves reported as an amount (µg, mg, µg/cm², …) instead of %.
   For these we need the dose to convert them to % released.
5. `ARTICLE`: the full text. Use it to resolve abbreviations, missing remainders, loadings and doses.

## What to produce

For EVERY formulation label in `FORMULATIONS` and `RELEASE_ONLY_LABELS` (keep each label exactly as given,
character for character; one object per label; do not invent new formulations), give the composition as
**wt% of the formulation as tested or administered**:

- in situ forming precursor (solution / low-viscosity liquid that forms LLC in water or in vivo): the precursor itself,
  before contact with water;
- preformed gel or bulk mesophase: the gel including its water;
- dispersion (cubosomes, hexosomes, nanoparticles, emulsions): the dispersion as tested, including the aqueous phase;
- solid, film, implant, powder: the material as made (dry if it is dry).

Put the state in `state`: `precursor` | `gel` | `dispersion` | `solution` | `suspension` | `solid` | `other`.

List every component with its wt% (water / buffer included as `water`), and the drug(s) separately under `drugs`.
Components plus drugs must sum to 100 (±0.5) when `complete` is true. Round to 2 decimals.

### Conversions

- `% w/w` of the whole formulation: take as reported (`how: "reported"`).
- `%` of a sub-mixture ("% of lipid mixture", "% of vehicle before drug addition", "lipid phase"): scale by that
  sub-mixture's mass fraction in the whole (`how: "scaled_from_submixture"`).
- Drug loadings: "x mg/g formulation" → x/10 wt%. "x mg per g lipid" → relative to the lipid mass. "x% drug added to the
  vehicle" means drug + vehicle = 100 + x parts unless the article says the x% is of the final formulation; then
  drug wt% = 100·x/(100+x) and every vehicle component is scaled by 100/(100+x) (`how: "loading_converted"`).
- `mol%`: convert to mass with the molecular weights in the table below (`how: "mol_to_wt"`). If a compound is not in the
  table, use its standard MW and state it in `notes`.
- Volumes (µL, mL, % v/v): convert to mass with the densities in the table below (`how: "volume_to_wt"`), and state any
  density you had to assume.
- Aqueous dispersions, solutions and buffers given per volume (mg/mL, "10% trehalose solution" without w/w or w/v):
  if the article gives nothing better, assume the aqueous system has a density of 1.00 g/mL and treat % w/v as % w/w
  for dilute aqueous solutions. Do the conversion (`how: "volume_to_wt"`), mark `complete: true` if everything else is
  known, and state the assumption in `notes`.
- Ratios ("GMO:water 7:3 w/w", "lipid:ethanol 6:4"): normalise to 100 (`how: "ratio_normalized"`).
- Amounts per batch (mg, g): convert to mass fractions (`how: "amount_to_wt"`).
- Only part of the composition given, but the remainder is unambiguous from the article (for example "implant with 10%
  hydroxyapatite in GMO" → GMO 90%): fill the remainder (`how: "remainder"`) and say so in `notes`.
- If the composition cannot be determined, set `complete: false`, give what is known, and say what is missing in
  `notes`. **Never invent numbers.** Use `how: "inferred_from_text"` only when the article states the value somewhere
  other than the formulation table.

### Component names

Map each raw component to a `canonical` name from the table below, using the article's own definitions for
abbreviations (TA, CO, SA, HD, ME, … differ between articles). If nothing fits, use `other:<short name>` and give its
class. Keep the raw name in `raw`.

### Doses (for converting amount-based release curves)

For every series in `NON_PERCENT_SERIES`, and for any other release test where the article states it, give:
`dose_mg` (mg of drug placed in one release vessel or cell), `sample_amount` (as stated, e.g. "0.5 g precursor"),
`area_cm2` (membrane or diffusion area, needed when release is per cm²), how you computed `dose_mg`, and a short quote as
`evidence`. Leave fields null when the article does not give them; do not guess. If a series in `NON_PERCENT_SERIES` is
not an amount at all (for example a mean dissolution time, a rate, or a concentration that cannot be related to the
dose), say so in `flags` and give no dose for it.

## Canonical component table

{VOCAB_TABLE}

## Output: one JSON object, nothing else

```json
{
  "study_id": "<as given>",
  "formulations": [
    {
      "label": "<exactly as given>",
      "state": "precursor",
      "complete": true,
      "components": [
        {"raw": "PT", "canonical": "phytantriol", "class": "lipid", "wt_pct": 63.62, "how": "loading_converted"},
        {"raw": "ET", "canonical": "ethanol", "class": "solvent", "wt_pct": 15.9, "how": "loading_converted"},
        {"raw": "water", "canonical": "water", "class": "aqueous", "wt_pct": 19.88, "how": "loading_converted"}
      ],
      "drugs": [{"name": "sinomenine hydrochloride", "wt_pct": 0.6, "raw": "6 mg/g", "how": "loading_converted"}],
      "sum_wt_pct": 100.0,
      "notes": "Vehicle PT/ET/water 64/16/20 w/w; 6 mg drug per g of formulation, vehicle scaled by 0.994."
    }
  ],
  "doses": [
    {"test": "<exact test name>", "label": "<label>", "dose_mg": 3.0, "sample_amount": "0.5 g formulation",
     "area_cm2": null, "how": "0.5 g x 6 mg/g", "evidence": "0.5 g of the formulation was placed in a dialysis bag"}
  ],
  "flags": ["anything a reviewer should check"]
}
```

The example values are illustrative only; derive everything from the article you are given.
