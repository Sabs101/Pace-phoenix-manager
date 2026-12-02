# PACE Phoenix HPC Manager

A local web app for running STAR-CCM+ CFD jobs on Georgia Tech's PACE Phoenix cluster without
typing Slurm commands. It connects over SSH, writes the job scripts and macros, submits them,
and lets you watch the queue, browse scratch, read logs, plot residuals and collect results.

Built by **Sabir** for GT Supersonics (GTSC). The RBV staged angle-of-attack scripts are
by **Akash**.

## What it can do

| Pipeline mode | What it runs |
| --- | --- |
| Full Automation Pipeline | Parameter sweep: one Slurm array task per row of `userParamsSweep.csv` (update parameters, mesh, solve, plots, reports) |
| Mesh Execution Only | Meshes a sim in place |
| Full Simulation Run Only | Sweep on a sim that is already meshed |
| Single Simulation | One case, no CSV or array |
| Sweep (beta continuation) | Steps sideslip from a converged sim, warm-starting each step |
| RBV Staged AoA (Akash's landing scripts) | Meshes once, then ramps alpha through stages (default 10° → 15° → 20°, Linear → QCR) in one solution; resumes from STAR autosaves after preemption |

The other tabs: **Execution & Queue** (submit, `squeue`, cancel), **File Manager** (browse and
tidy scratch), **Log Diagnostics** (live log, residual plot, common-error matcher) and
**Results Viewer** (collects `reports.out` / `params.out` across cases).

## Setup (once)

1. Install **Python 3.10 or newer** from python.org. On Windows, tick "Add python.exe to PATH".
2. Download this repo: **Code → Download ZIP** and unzip it, or `git clone` it.
3. Open a terminal in the folder and install the libraries:
   ```
   pip install -r requirements.txt
   ```

## Starting the app

- **Windows:** double-click `Pace Phoenix.vbs`. The app opens in your browser after a few seconds.
  Double-clicking again just reopens the tab. To make a desktop shortcut, right-click the `.vbs`
  file → Send to → Desktop.
- **Mac / Linux:** run `streamlit run app.py` in the folder.

If the browser says "localhost refused to connect", open `pace_launcher.log` in the app folder:
it holds Streamlit's output, including any error.

## First use

1. In the sidebar, enter your **GT username** and **password + Duo** (for example `mypassword,1`
   for a Duo push), then click **Connect to PACE**.
2. The app finds your scratch folder by itself (shown under "SSH connected"). This also works if
   your PACE home folder is missing.
3. Check **Job Configuration**: email (blank = `<username>@gatech.edu`), account `paceship-rbp`,
   QOS (`embers` is free but preemptible, `inferno` is paid), nodes, cores, walltime, memory.
4. Pick or create a **results folder**. Every case of a run goes in `<results folder>/case_N/`.

Your settings are saved in `pace_settings.json` next to `app.py`. Passwords and Duo codes are
never saved.

## Running an RBV case

1. Upload the unmeshed template sim (e.g. `RBV_Base_Case_Updated.sim`) to the top level of your
   scratch folder with Globus or `scp`:
   ```
   scp RBV_Base_Case_Updated.sim <username>@login-phoenix.pace.gatech.edu:~/scratch/
   ```
   (If your PACE home folder is missing, use the full scratch path the app shows instead of `~/scratch`.)
2. **Script Generator:** choose **RBV Staged AoA**, enter the sim name, and edit the stage table
   (alpha, iterations, QCR) and the CSV rows if needed. Untick "Test run" and set the array range
   to run more than case 0.
3. **Execution & Queue:** click **Prepare Files and Submit RBV Job**. The app uploads Akash's
   macros, the CSV and the job script into the results folder, creates the case folders and runs
   `sbatch`.
4. **If embers preempts a job, submit again.** Unfinished cases continue from their newest
   autosave and finished cases are skipped. Tick "Start the selected cases from scratch" only to
   throw that progress away.

The sim needs STAR's Auto Save switched on (every 50 iterations, keep 2 files) for resuming to work.

## Files

| Path | What it is |
| --- | --- |
| `app.py` | The whole app (Streamlit) |
| `Pace Phoenix.vbs` | Windows launcher (starts the app without a console window) |
| `rbv_scripts/` | Akash's RBV macros and job-script template, uploaded by the RBV mode |
| `fm_component/` | File manager widget |
| `requirements.txt` | Python libraries |
