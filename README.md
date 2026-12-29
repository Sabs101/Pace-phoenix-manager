# Pace Manager

Local interface for submitting and monitoring STAR-CCM+ jobs on Georgia Tech PACE Phoenix.

## Requirements

- Georgia Tech PACE account with Phoenix and STAR-CCM+ access
- Campus network or Georgia Tech VPN
- Python 3.10 or newer (unless Python is already available in the environment)

## Run

**Windows:** launch `Pace.exe` or `Start Pace.vbs`.

**From Python:**

```bash
python -m pip install -r requirements.txt
python pace.py
```

Use `python3` instead of `python` where required.

**Practice mode:** run `python pace.py --practice`. It rehearses everything on a pretend PACE in a folder on your computer. Any username and password work, nothing is sent anywhere, and a run takes about two minutes. The solver numbers are invented. Put `diverge`, `drift` or `fail` in a run's name to rehearse those problems.

**Tests:** `python -m unittest discover tests`

## Submit a run

1. Connect to Phoenix with your Georgia Tech credentials.
2. Select the `.sim` file and run type.
3. Set parameters and compute resources.
4. Review the checks and submit the job.
5. Monitor the run and download available results from the Runs page.

Jobs run on Phoenix and continue after the local application is closed. Login credentials are not stored.

## Team presets

- **Import a preset** (or drop files on the page) accepts any scripts: a ZIP, loose files, or a preset a teammate shared. **Import a folder** does the same for a folder. Pace saves the files and runs them exactly as written.
- Something has to start the rest: a STAR-CCM+ macro, a shell or Slurm script, or a Python script. Pace usually finds it, and asks if it can't tell. You can change it under **Starts with**.
- The review screen shows which scripts your team changed, the settings found in them, and anything that needs attention. A new macro that nothing starts runs first; untick it if that's not what you want.
- When a macro starts the package, Pace uses its own job script and keeps the queue, time, cores, memory, account and STAR-CCM+ version from yours. When a shell or Slurm script starts it, that script itself runs inside each case folder.
- `.sim` files are chosen for each run and are never part of a preset. Other files that aren't text, or are over 1 MB, are left out and listed.
- Scripts carry on after an interruption only if they are written to. Macros should look for `resume.flag` in the case folder, as the RBV scripts do.
- **Share** saves a preset as one file to send to a teammate.
- Custom presets can be added and removed. The two built-in presets cannot be deleted.
- Presets are stored as JSON files in the application's `presets/` folder. Keep this folder writable when adding or editing presets.

## Checking results

- **Finished with invalid results** means a report came out as NaN or infinity. Don't use that case.
- **May not be converged** means a force or moment was still changing at the end: its average moved more than 1%, or it swung by more than 5%, over the last part of the run. The same check is in the `convergence` column of the results table. It is a prompt to look at the plot, not proof either way. The limits are at the top of `pace_app/convergence.py`.
- Live plot colors are listed at the top of the plot section in `pace_app/static/drawing.js`.

## Notes

- **Interruptions on `embers`:** PACE can stop a free job any time after its first hour, and always at its time limit. A small helper job per case notices and sends the case back in to carry on from its newest save. A case is given up only after 10 tries in a row without a new save. On the paid queue it is resubmitted at most twice.
- Single runs and parameter sweeps save just before the one-hour mark, just before the time limit, and every 5 to 30 minutes in between. Staged runs, and runs that use the file's stopping criteria, rely on Auto Save in the `.sim`, so turn it on.
- "Cases at once" also covers recovered cases in runs submitted with this version or later. A recovered case may wait for a running one to end.

- The free `embers` queue may preempt jobs. Use the paid queue only when appropriate for the project allocation.
- Recovery requires a usable STAR-CCM+ checkpoint. Enable Auto Save in the simulation when checkpoint recovery is needed.
- Parameter names and units must match the global parameters in the selected `.sim` file.
