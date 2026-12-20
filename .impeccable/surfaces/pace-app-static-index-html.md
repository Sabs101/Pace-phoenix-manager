---
version: 1
slug: "pace-app-static-index-html"
primary_target: "pace_app/static/index.html"
related_targets: []
---

# Pace app: connect, new run, runs, save

Scope: the whole app, replacing the Streamlit screens. Mode: Operate.
Audience: GT Supersonics members, from first-timers to people who know Slurm, on their own laptops between classes.
Job: take a .sim file to PACE, watch it, and bring the solved file home.
Proof: real run status, iterations, log lines and residuals. Never invented numbers.
Constraints: laptop first, movable to a server later. Single run and sweep up front; everything else under Advanced. Mesh first by default. Free queue by default; paid queue needs a confirmation. Team logo and colors are still to come.

## Direction contract

- THESIS: A run is one continuous line from laptop to supercomputer and back. Refuses the settings-panel dashboard.
- OWN-WORLD: White ground, near-black ink, one red for the live path and primary action, one blue for bringing files home, warm grey for what has not happened. Hanken Grotesk, large flush-left headings, hairline columns, square corners.
- STORY: The visitor sees which run needs them, how long is left, and how to get the result.
- FIRST VIEWPORT: Top bar with four sections and New run at the right. Runs listed in a 400px left column. The open run fills the right: name at 44px, time left, Save to my laptop, the red line through Queued, Meshing, Solving, Saved, then residuals beside the latest lines.
- FORM: Mission manual, position 1 of the grounded list, chosen by the user over the dealt direction. seed:effee5f9b7a49a39
- FINISH: "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
