## Additional focus for this article: phase data

This article was selected because it likely reports PHASE STRUCTURE as a function of composition or conditions. In addition to the rules above:

- Record EVERY composition for which a phase is identified in the text or tables (including drug-free ones and pure lipid/water mixtures), each as its own formulation with its own label.
- For water content series, temperature series, additive or drug concentration series: one formulation per composition, and one `phase` entry per composition × condition (put temperature in `temp_raw`, water content or hydration time in `state` if it is not part of `comp`).
- Record lattice parameters or d-spacings with their type and unit exactly as reported.
- Phase diagrams shown only as figures: add one `phase_diagrams` entry per diagram with the components on the axes, the composition and temperature ranges, the phases labelled, and list the figure in `digitize` (e.g. "Fig 2: pseudoternary diagram GMO/ethanol/water at 25 °C, regions L2, Lalpha, cubic, H2").
- Release, rheology and in vivo data still go in their sections if present, but phase data has priority.
