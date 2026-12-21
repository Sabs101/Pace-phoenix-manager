# Pace

Run STAR-CCM+ cases on Georgia Tech's PACE Phoenix cluster from your own laptop, without typing Slurm commands.

Choose a `.sim` file, submit it, watch it solve, and save the solved file to any folder you like.

Built by **Sabir** for GT Supersonics (GTSC). The RBV staged angle-of-attack scripts are by **Akash**.

## Set up (once)

1. Install **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/). On Windows, tick "Add python.exe to PATH" on the first screen.
2. On this page, choose **Code → Download ZIP** and unzip it, or `git clone` it.
3. Start Pace (below). The first time, it offers to install the free libraries it needs.

## Start it

- **Windows:** double-click `Start Pace.vbs`. Pace opens in your browser. Double-clicking again reopens the same one.
- **Mac or Linux:** run `python3 pace.py` in this folder.

You need to be on campus or on the **GT VPN** (GlobalProtect).

## Use it

1. **Connect.** Sign in with your GT username and password. PACE doesn't ask for Duo, because the VPN already did. Nothing you type there is saved.
2. **New run.** Choose a `.sim` file and the PACE folder to keep the run in, then one simulation or a sweep of many cases. The last step shows the queue (QOS), time limit (walltime), computers (nodes), cores and memory; CFL, account and STAR-CCM+ version are under More settings. Pace checks everything with PACE before it submits.
3. **Runs.** See the stage, time left, latest log lines, and residual and force plots. You can close Pace; runs keep going. Jobs started some other way, such as from the original app, are listed under Other jobs on PACE; choose Watch it here to follow one.
4. **Save to my laptop.** Pick a folder. If the copy stops part way, it carries on from where it left off.

### Good to know

- **Free or paid.** Runs use the free queue (`embers`) unless you choose the paid one (`inferno`), which charges the team's account and asks you to confirm.
- **Interruptions.** PACE can stop free runs at any time, so Pace saves a checkpoint after meshing and every 15 minutes while solving. An interrupted run continues by itself, up to 10 times (2 on the paid queue).
- **Failures.** When a case fails, Pace reads the log and says what went wrong and what to do.
- **Sweeps.** Column names in the case table must match the global parameters in your `.sim`, including capital letters. A case with a name that doesn't match stops before it solves and tells you. Run the first case as a test; one click then runs them all.
- **More kinds of run.** RBV staged landing, sideslip continuation and mesh only are under "More kinds of run". RBV runs can set the CFL too; it's applied once, after meshing.
- **Where runs go.** Each run gets a folder named after it inside the folder you pick (`pace_runs` unless you choose another). The run page shows the path, with a button to copy it. PACE files has copy buttons for every name.
- **Light or dark.** Pace follows your laptop's setting. The switch in the top bar, or Settings, picks one for good.
- **Uploading.** You can use the rest of the app while a file uploads. Keep the tab open and the laptop awake.

The RBV run needs a global parameter named `alpha`, the SST K-Omega turbulence model, and STAR-CCM+'s Auto Save switched on in the `.sim` (every 50 iterations, keep 2 files).

## Share settings with the team

Set up a run, open **More settings** on the last step, and choose **Save these settings as a team preset**. That writes a file in `presets/`. Commit it, and everyone has it the next time they update.

## The original app

The first version still works: double-click `Pace Phoenix.vbs`, or run `streamlit run app.py`. To see its results in the new app, choose **Add results from the original app** under your runs.

## For whoever looks after the code

| Path | What it is |
| --- | --- |
| `pace.py`, `Start Pace.vbs` | Start the app |
| `pace_app/server.py` | The local web server and its `/api` addresses |
| `pace_app/runs.py` | Settings, checks, submitting, stopping, and working out each case's status |
| `pace_app/cluster.py` | The SSH connection to PACE |
| `pace_app/transfers.py` | Copying results to the laptop, with resume |
| `pace_app/failures.py` | Plain-English failure messages. Add a new one to the list at the top |
| `pace_app/engine.py` | Scripts, macros and log parsing, moved unchanged from `app.py` |
| `pace_app/macros/PaceCase.java` | The STAR-CCM+ macro that runs a case and saves checkpoints |
| `pace_app/scripts/run.sbatch` | The Slurm script for a run |
| `pace_app/remote_status.py` | Runs on PACE to collect the status of every run in one go |
| `pace_app/static/` | The screens. Team colors are at the top of `app.css` |
| `rbv_scripts/` | Akash's macros and job script |
| `practice/` | A pretend PACE for testing |

Each run gets its own folder, `<scratch>/pace_runs/<run>/`, so runs can't overwrite each other. Uploaded files go in `<scratch>/pace_sims/`.

**Try changes without PACE.** In two terminals:

```
python practice/practice_pace.py
python pace.py --practice
```

Sign in with any username and the password `practice`. A `.sim` with `fail-mesh`, `fail-license`, `fail-diverge` or `capital-alpha` in its name fails that way. On Windows this needs Git for Windows.

**Run the tests:** `python -m unittest discover tests`
