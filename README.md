# Pace Manager v1.0.4

Run STAR-CCM+ cases on Georgia Tech's PACE Phoenix cluster from your own laptop, without typing Slurm commands.

**Release:** v1.0.4 (bug-fix update). Separates local downloads for different runs, handles non-finite report values, rejects blank required numeric inputs, prevents parallel polling loops and serializes settings updates. Preserves all previous v1.0.3 fixes, presets, solver settings and checkpoint frequency. The offline regression and fault-injection suite (67 Python tests) and all five JavaScript suites passed. SSH integration, production PACE/STAR-CCM+ and real Windows launch remain to be verified.

Choose a `.sim` file, submit it, watch it solve, and save the solved file to any folder you like.

**Packages:** Use the final ZIP for everyday use. The source ZIP contains all of the runtime plus the development tests, practice cluster, launcher build source, Git metadata, and change history. Both retain the current built-in presets and optional RBV examples.

Built by **Sabir** for GT Supersonics (GTSC). The RBV staged angle-of-attack scripts are by **Akash**.

## Set up (once)

1. Install **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/). On Windows, tick "Add python.exe to PATH" on the first screen.
2. On this page, choose **Code → Download ZIP** and unzip it, or `git clone` it.
3. Start Pace (below). The first time, it offers to install the free libraries it needs.

## Start it

- **Windows (64-bit):** double-click `Pace.exe` (the red-and-white Pace logo). Keep the extracted folder together. Pace opens in your browser; double-clicking again reopens the same one. If Windows blocks the unsigned launcher or you are on another Windows architecture, use `Start Pace.vbs` or run `python pace.py` instead.
- **Mac or Linux:** run `python3 pace.py` in this folder.

You need to be on campus or on the **GT VPN** (GlobalProtect).

## Use it

1. **Connect.** Sign in with your GT username and password. PACE doesn't ask for Duo, because the VPN already did. Nothing you type there is saved.
2. **New run.** Choose a `.sim` file and the PACE folder to keep the run in, then one simulation or a Parameter Sweep. The last step shows the queue (QOS), time limit (walltime), computers (nodes), cores and memory; CFL, account and STAR-CCM+ version are under More settings. Pace checks everything with PACE before it submits.
3. **Runs.** See the curved stage path, time left, and an expandable solver log. Completed cases show the original STAR-CCM+ plot PNGs when available, with residual/force/other tabs and sweep-condition selection. Open an image full-size or download its original bytes. Live log charts use dense major/minor engineering grids, scientific logarithmic residual ticks, a colored toggleable legend, collapsible live values, and zoom plus CSV/PNG exports. Chart labels adapt to the available width. A restarted solver replaces discarded history starting with the first new iteration; if it has not produced any iteration rows yet, the earlier plot is explicitly labelled as previous-attempt data. Lift, drag, pitching moment and every other non-residual monitor have their own independently scaled chart; no monitor-overlay mode is available. Charts are rendered on your laptop from the existing log, without changing the running simulation. All points are supplied through 8,000 iterations; longer histories retain recent values and extrema. Native PNGs remain unchanged. You can close Pace; runs keep going. Jobs started some other way, such as from the original app, are listed under Other jobs on PACE; choose Watch it here to follow one.
4. **Save to my laptop.** Pick a folder. Plot pictures are selected by default when present; tick the simulation, result numbers or logs if wanted. Original PNGs are copied unchanged into case/plots folders, grouped by sweep condition, with short names. Result tables and logs have separate folders. Transfer recovery metadata stays in the app data folder, not next to the pictures. Stop pauses only the local download and keeps partial files; Resume continues the copy. Pace creates a folder named for the run and adds a numeric suffix if that name is already taken. Additional saves of the same run into the same selected parent reuse the folder that v1.0.4 reserved for it, even after reopening Pace. Older or unowned folders are preserved; Pace creates a new sibling folder instead of overwriting them. Unscoped saved-status records and partial downloads from earlier releases cannot be confidently linked to a specific run, so they are not automatically adopted. No transfer metadata is added to results folders.

### Good to know

- **Free or paid.** Runs use the free queue (`embers`) unless you choose the paid one (`inferno`), which charges the team's account and asks you to confirm.
- **Interruptions.** PACE can stop free runs at any time. Ordinary runs save a checkpoint after meshing and every 15 minutes while solving; staged runs use STAR’s Auto Save. Recovery is attempted when a checkpoint exists, up to 10 times (2 on the paid queue).
- **Failures.** When a case fails, Pace reads the log and says what went wrong and what to do.
- **Sweeps.** Column names in the case table must match the global parameters in your `.sim`, including capital letters. A case with a name that doesn't match stops before it solves and tells you. Run the first case as a test; one click then runs them all.
- **More kinds of run.** Staged parameter sweep, sideslip continuation and mesh only are under "More kinds of run". Staged runs can set the CFL too; it is applied once, after meshing.
- **Where runs go.** Each run gets a folder named after it inside the folder you pick (`pace_runs` unless you choose another). The run page shows the path, with a button to copy it. PACE files has copy buttons for every name.
- **Light or dark.** Pace follows your laptop's setting. The switch in the top bar, or Settings, picks one for good.
- **Uploading.** You can use the rest of the app while a file uploads. Keep the tab open and the laptop awake. Uploads publish complete files with an atomic no-overwrite rename on PACE. A collision returns an existing-file prompt, even if another computer uploads the same name mid-transfer. Explicitly confirming replacement permits overwriting that path.

### Reliable job actions

- Each New run draft has a durable submission reservation on PACE so resending the same draft cannot create a second solver job. If a job is accepted but confirmation is lost, the run folder is preserved. Open **Runs** and verify the scheduler before starting another draft. A new draft is a deliberately separate submission.
- Stop and Start again require a live queue check. A stopped case may still be cancelling, or a recovery job may still be queued; wait until those are gone. Resource changes also require all cases that share the launcher to be idle.
- If Slurm does not answer or a submission cannot be confirmed, the status is **Queue status unavailable** or **Submission not confirmed**, not Failed. If the previous submission has not been reconciled with Slurm's accounting, Pace will not blindly submit a duplicate. Ask a knowledgeable teammate or PACE support to verify an unresolved submission.
- A case is **Finished** only when its completion marker and expected nonempty saved simulation exist. **Saved simulation missing** means you should verify/restore the file or use the settings for a separate new run; Pace will not automatically overwrite a completion marker. The check is not a guarantee of STAR-CCM+ file integrity or CFD convergence.
- If a completion marker exists but the expected final simulation is missing, **Start again** is available for supported single, meshing, independent sweep and staged runs with a checkpoint. Pace rechecks the result, checkpoint, queue and accounting under the run lock before clearing the stale marker. It will not overwrite a restored result or restart without a checkpoint on this recovery path. If no checkpoint remains, restore the result or use the settings for a new run.
- Recovery messages reflect whether a nonempty checkpoint candidate exists. Staged runs still use the autosave configuration in the original simulation; there is no additional automatic creation of .sim checkpoints in this release. If the scheduler refuses a dependent recovery watcher, the run page reports that automatic recovery was not scheduled.

### Delete files or folders from PACE

Open **PACE files**, find a file or folder, and click **Delete** or **Delete folder**.
The confirmation identifies the item and warns that folder deletion permanently removes
all nested files, including autosaves and results. Deletion refuses paths outside your
scratch folder, the scratch root, the top-level `pace_runs` and `pace_sims` directories,
and locations overlapping jobs in the live Slurm queue (including recovery jobs).
If the queue cannot be checked, deletion is refused. Wait for saves to your laptop
or uploads in the folder to finish first. A symbolic link can be deleted without
deleting its destination; deleting an actual results folder also removes direct
run-index shortcuts pointing into it. Results on your laptop are untouched.
Team presets can still be used and saved, but cannot be deleted through the app.

### Multi-node runs and resuming on more cores

For a large run, select multiple computers (nodes) and cores **per node**. For example,
4 nodes × 24 cores = 96 ranks; 6,000 MB per core requests 144 GB per node.
The launcher puts the unique machine file inside the case's shared scratch directory,
not node-local `/tmp`, checks all allocated ranks, and cleans it up on exit.
This applies to the new app's single, mesh, independent sweep, staged sweep and
continuation launchers. The practice cluster checks rank counts and simulates multiple nodes;
actual MPI performance and distributed launch still need verification on PACE.

To resize a running staged case, wait for a completed STAR autosave, stop it via Pace,
wait until the run is stopped, then click **Start again** on that same run. Choose the
new node count, cores per node and memory per core. Do not use "Use these settings for a
new run" to resume; that starts a separate case. Pace upgrades older app-generated
staged/ordinary launch scripts automatically on restart; it preserves the old script
as a backup, and leaves existing macros, CSVs, autosaves and stage reports alone.
The launcher checks and reloads the newest usable checkpoint as before. If no checkpoint
exists, it starts from the beginning. Resource changes apply to the run's shared job
script and its future retries; other cases must be stopped or finished first.
Continuation resizes are not exposed because those scripts embed their expected core count.
Existing jobs are not modified while they run.

### RBV landing and cruise (updated team workflow)

Optional RBV examples are in `examples/presets/`. Copy the desired JSON into `presets/` to make it available under Team presets, then choose the matching fresh, iteration-0 .sim file. No project-specific preset is installed by default. Pace generates the case folders, parameter CSVs, Slurm scripts, and Java macros; no manual init or sbatch command is needed. The supplied script archives use the following defaults:

| Setting | Landing | Cruise |
|---|---:|---:|
| airSpeed (m/s) | 20.1168 | 245.872 |
| density (kg/m³) | 1.225 | 1.121 |
| dynamicViscosity (Pa·s) | 1.79e-5 | 1.76e-5 |
| speedOfSound (m/s) | 340.3 | 336.8 |
| initial alpha, beta | 0, 0 | 0, 0 |
| 10° / Linear | 1,000 | 1,000 |
| 15° / Linear | 500 | 500 |
| 20° / QCR | 1,500 | 1,000 |
| Total iterations | 3,000 | 2,500 |

These are the literal settings from the provided CSV and Java files, not independently validated cruise or landing conditions. In particular, the cruise script also specifies 10°, 15°, 20°; confirm that schedule with the team lead before running. The app does not transform a landing simulation into a cruise simulation. Choose the correct template yourself (including the correct geometry and physics/boundary conditions). Both presets share the recovery-enabled landing macro implementation.

For any study, choose **New run → More kinds of run → Staged parameter sweep**. Enter the exact scalar parameter name and desired stage values in its display units; turn off SST switching to leave the file's model alone, or choose Linear/QCR for each stage if your SST model supports it. The case table sets initial/fixed values and can contain independent cases. The staged parameter overrides its table value during solution. A stage must not require remeshing; use a normal independent sweep for geometry or mesh changes. The team presets use SST K-Omega and parameter alpha. Enable STAR Auto Save in the template (e.g. every 50 iterations, keep 2 files) for checkpoint recovery; Pace cannot guarantee recovery before the first valid checkpoint. If the watcher cannot recover, use **Start again** after checking the logs. Existing remote jobs retain the scripts originally submitted with them.

**Results:** Each stage writes a separate report snapshot before the next stage changes the operating point. Download the results table on the run page for one row per stage per case; it includes the stage value, cumulative iteration, constitutive option and report values (including CL/CD if present in the template). Stage-end values are not a convergence certification or an average. Missing stage reports remain blank; legacy runs only have final-stage reports. Save to my laptop → result numbers also copies each stage's raw report file into the case's results folder. Original STAR-CCM+ plots and the final solved simulation are still saved. The app does not automatically add coefficient reports absent from the simulation.

## Share settings with the team

Set up a run, open **More settings** on the last step, and choose **Save these settings as a team preset**. That writes a file in `presets/`. Commit it, and everyone has it the next time they update.

The built-in **Parameter Sweep** preset retains the example alpha/beta table, but it is not angle-specific. Use any numeric scalar global parameter with its exact STAR-CCM+ name and display units. Use **Build from ranges** to form all combinations, e.g. alpha = 0 to 20 by 5 and beta = 0 to 8 by 2 on separate lines (25 cases). Descending and scientific-notation ranges are supported. You can also paste a table or import CSV; a CSV ID column is reserved for case numbers and ignored. The app rejects invalid or over-500-case tables without replacing the existing table. Each ordinary sweep case is independent; keep meshing enabled when a parameter changes geometry or affects mesh validity. Staged parameter sweeps and continuation remain separate workflows. The simulation parameters must already drive the geometry/physics; the app cannot verify this from a filename.

## The original app

The original Streamlit version is distributed separately as `pace-legacy.zip`; its application, launcher, legacy icon and dependencies are not bundled in this modern distribution. To see its results in the new app, choose **Add results from the original app** under your runs.

## For whoever looks after the code

The development-only folders and instructions below require the **source ZIP**. The smaller final ZIP contains only the active application, runtime scripts, presets and examples.

| Path | What it is |
| --- | --- |
| `Pace.exe`, `Start Pace.vbs`, `pace.py` | Windows launcher, fallback launcher, and main entry point |
| `launcher/` | Reproducible native Windows launcher source and logo |
| `pace_app/server.py` | The local web server and its `/api` addresses |
| `pace_app/runs.py` | Settings, checks, submitting, stopping, and working out each case's status |
| `pace_app/cluster.py` | The SSH connection to PACE |
| `pace_app/transfers.py` | Copying results to the laptop, with resume |
| `pace_app/failures.py` | Plain-English failure messages. Add a new one to the list at the top |
| `pace_app/engine.py` | Scripts, macros and log parsing |
| `pace_app/macros/PaceCase.java` | The STAR-CCM+ macro that runs a case and saves checkpoints |
| `pace_app/scripts/run.sbatch` | The Slurm script for a run |
| `pace_app/remote_status.py` | Runs on PACE to collect the status of every run in one go |
| `pace_app/static/` | The screens. Team colors are at the top of `app.css` |
| `pace_app/static/live-plots.js`, `drawing.js` | Independent scientific live chart selection, rendering and exports |
| `rbv_scripts/` | Akash's macros and job script |
| `practice/` | A pretend PACE for testing |

Each run gets its own folder, `<scratch>/pace_runs/<run>/`, so runs can't overwrite each other. Uploaded files go in `<scratch>/pace_sims/`.

**Try changes without PACE.** In two terminals:

```
python practice/practice_pace.py
python pace.py --practice
```

Sign in with any username and the password `practice`. A `.sim` with `fail-mesh`, `fail-license`, `fail-diverge` or `capital-alpha` in its name fails that way. On Windows this needs Git for Windows.

**Run the tests:** `python -m unittest discover -s tests`. With Node.js installed, also run the five `tests/*.mjs` smoke/regression tests. The fault-injection tests use temporary local folders and mock Slurm, never your PACE files.

## Updating this version

Close the previous Pace server before opening this folder. Your PACE run files are unchanged. If needed, install updated dependencies with `python -m pip install -r requirements.txt`. See `FIXES.md` in the separate source ZIP for the patch details and verification.
