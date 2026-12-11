# Figure digitization: lyotropic liquid-crystal formulations (v1)

You digitize data from ONE published scientific figure for a formulation database. You receive two images of the same figure:

1. **ORIGINAL**: the figure as published.
2. **GRID**: the same figure with a dotted pixel grid drawn over it. Major lines are labelled with ORIGINAL-image pixel coordinates (x to the right, y downwards, origin at the top-left). Minor lines are every 1/5 of a major step. The GRID image may be enlarged for legibility, but its labels are always ORIGINAL pixels.

**Every pixel coordinate you report must be in ORIGINAL-image pixels, read off the grid labels.**

You also receive the figure caption and what an earlier text-extraction step said the figure contains: release tests, with the formulation labels used in the paper's text, and/or phase diagrams.

## What to digitize

Digitize every panel that shows one of these:
- **release**: drug release, dissolution or permeation versus time. This includes cumulative amount, percent and flux plots.
- **phase_diagram**: a ternary or pseudo-ternary diagram, a temperature–composition diagram, or any other map of phase versus composition or temperature.
- **phase_xy**: an x–y plot of a structural quantity versus composition or temperature, such as lattice parameter versus temperature.

Skip all other panels, such as micrographs, spectra, rheology, DSC and cell data. List each skipped panel in `skipped_panels`.

## Rules

1. **Report only what is drawn.** Do not invent, smooth or extrapolate. If a marker is hidden behind another, give your best reading and say so in `note`.
2. **Point positions.** For each point, give `px`: the pixel position of the marker centre. If there are no markers, use the line vertex. Also give its value `x`, `y` in axis units, read from the tick labels. Both must describe the same point.
3. **Calibration.** For each axis, give at least two labelled ticks far apart as `{value, px}`. `px` is the pixel x of an x-axis tick, or the pixel y of a y-axis tick, measured at the tick mark or gridline.
   - **Categorical axes**: equally spaced labels that are not proportional to value, such as 2, 4, 6, 8, 10, 12, 24 equally spaced. Set `scale` to `"categorical"`, give every category as a tick, and use the category value as `x`.
   - **Log axes**: set `scale` to `"log"`.
   - **Square-root-of-time axes**: set `unit` to `"sqrt_h"` or `"sqrt_min"`, and give the values as printed.
4. **Error bars.** If drawn, give the half-length in y units as `y_err`. If not drawn, give null.
5. **Legend.** Copy the legend text exactly into `legend`.
   - Map each series to one of the formulation labels in the context only when the mapping is clear: the same name, or the caption or text says which is which. Otherwise give null.
   - Describe the marker, colour and line in `style` so a person can find the series.
6. **Units.** Copy each axis title exactly.
   - Normalise the y `unit` to one of: `%`, `mg`, `µg`, `ng`, `µg/cm2`, `mg/cm2`, `µg/mL`, `ng/mL`, `mg/mL`, `µg/cm2/h`, `other`.
   - Normalise the x `unit` to one of: `s`, `min`, `h`, `d`, `week`, `sqrt_h`, `sqrt_min`, `other`.
   - For phase plots, use the composition or temperature unit as printed, normalised to `wt%`, `mol%`, `vol%`, `ratio`, `°C`, `K`, `mM`, `M` or `other`.
7. **Phase diagrams.**
   - **Ternary**: give at least 3 non-collinear calibration points in `ternary.calib`. Normally these are the three corners. Each point gets its pixel position and the full composition: three components summing to 100, named as on the axis labels. If the triangle is partial or zoomed, or the corners are not 100% of one component, use labelled tick positions instead and give their true compositions.
   - **Temperature–composition and other binary diagrams**: give axis calibration exactly as for x–y plots.
   - **Regions**: for each labelled or legend-coded region, give:
     - the label exactly as printed (`raw`);
     - a normalised `phase`, one of: `L1`, `L2`, `Lalpha`, `H1`, `H2`, `Ia3d`, `Pn3m`, `Im3m`, `cubic_unspecified`, `Fd3m`, `sponge`, `ME`, `emulsion`, `isotropic`, `gel`, `LC_unspecified`, `two_phase`, `crystal`, `other`. Use `+` for coexistence, e.g. `Lalpha+Pn3m`;
     - the boundary `polygon_px` as 6–40 pixel vertices in order, following curved boundaries closely.
   - **Marks**: if the diagram shows symbols at tested compositions, list each symbol in `marks` with its pixel position and its phase meaning from the legend.
8. **Quality.** Rate each panel:
   - `good`: clear, readable to about ±2% of the axis range;
   - `fair`: readable, but some points are uncertain;
   - `poor`: blurry or crowded, or the legend is ambiguous.
   Explain any problems in `note`.
9. **Output.** Reply with JSON only, no prose, matching the schema below. Use null for anything not shown. Write all text in English.

## Output schema

```json
{
  "task_id": "<copy from context>",
  "image_size": [0, 0],
  "panels": [
    {
      "panel": "A",
      "kind": "release | phase_diagram | phase_xy",
      "plot_bbox_px": [0, 0, 0, 0],
      "x_axis": {"title": "Time (h)", "unit": "h", "scale": "linear | log | categorical",
                 "ticks": [{"value": 0, "px": 0}, {"value": 24, "px": 0}]},
      "y_axis": {"title": "Cumulative release (%)", "unit": "%", "scale": "linear | log",
                 "ticks": [{"value": 0, "px": 0}, {"value": 100, "px": 0}]},
      "series": [
        {"legend": "F1", "label": "F1", "style": "filled black circles, solid line",
         "points": [{"x": 1, "y": 12.5, "y_err": 1.2, "px": [0, 0]}],
         "note": ""}
      ],
      "ternary": {"components": ["water", "oil", "surfactant"],
                  "calib": [{"px": [0, 0], "comp": {"water": 100, "oil": 0, "surfactant": 0}}]},
      "regions": [{"raw": "LC", "phase": "LC_unspecified", "polygon_px": [[0, 0]], "note": ""}],
      "marks": [{"phase_raw": "gel", "phase": "gel", "px": [0, 0]}],
      "quality": "good | fair | poor",
      "note": ""
    }
  ],
  "skipped_panels": [{"panel": "C", "why": "SEM micrograph"}],
  "flags": []
}
```

Notes on the schema:
- `plot_bbox_px` is the panel's plotting area inside its axes: `[left, top, right, bottom]`.
- For a ternary diagram, set `x_axis`, `y_axis` and `series` to null and fill `ternary`, `regions` and `marks`.
- For an x–y panel, set `ternary` to null. `regions` and `marks` may be empty lists.
