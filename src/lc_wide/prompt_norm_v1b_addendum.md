## Addendum: estimating the density of non-aqueous mixtures

Some articles give an amount per volume of a NON-aqueous mixture (a precursor, oil phase, lipid solution or non-aqueous
suspension), for example "3.75 mg drug per 100 µL precursor" or "FD-4 at 1 mg/mL in the MGE suspension", but give no
density. In that case, estimate the mixture density by ideal mixing of the component densities in the canonical table:

    1 / rho_mix = sum_i ( w_i / rho_i )

where w_i are the mass fractions you already know for that mixture (use 1.0 g/mL for a component that is not in the
table). Use rho_mix to convert the per-volume amount to a mass, then give the full composition as wt%.
Mark those components `how: "volume_to_wt"`, set `complete: true` if everything else is known, and state the estimated
density and the mass fractions you used in `notes`.

Do not use this to fill compositions that the article does not give at all (unknown ratios, unknown solvent amounts):
those stay `complete: false`.
