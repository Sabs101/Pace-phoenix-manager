# Pace Manager

**STAR-CCM+ simulation management for Georgia Tech's PACE Phoenix cluster**

Pace Manager is a desktop-launched, browser-based application that simplifies computational fluid dynamics (CFD) workflows on a high-performance computing (HPC) cluster. It provides a single interface for configuring simulations, generating Slurm jobs, monitoring convergence, managing files, and downloading results.

Developed for **GT Supersonics** to streamline aerodynamic simulation campaigns and reduce repetitive command-line work.

## Key capabilities

- **Automated HPC submission** — Generate STAR-CCM+ macros, parameter files, Slurm scripts, and job arrays from configurable simulation settings.
- **Parallel execution** — Allocate nodes, cores, memory, and walltime; control how many sweep cases run concurrently.
- **Live convergence monitoring** — View residuals and individual force and moment histories, solver logs, and case progress. Export charts as PNG or CSV.
- **Checkpoint-aware recovery** — Stop and restart supported simulations from available checkpoints, including resource adjustments for eligible jobs.
- **Results management** — Browse remote files, view native STAR-CCM+ plots, export report data, and resume interrupted downloads.
- **Reusable configurations** — Save team presets and import parameter tables from CSV or spreadsheet data.

## Simulation workflows

| Workflow | Purpose |
| --- | --- |
| Single run | Mesh and solve an individual simulation. |
| Parameter sweep | Run independent cases across a table of scalar parameter values. |
| Staged parameter sweep | Change a parameter through successive stages within a solution and collect stage-level reports. |
| Sideslip continuation | Advance a solution through successive sideslip angles. |
| Mesh only | Generate and save the mesh without solving. |

## Getting started

### Requirements

- Python 3.10 or newer
- A Georgia Tech PACE account with access to Phoenix and STAR-CCM+
- Campus network or the Georgia Tech VPN (GlobalProtect)

### Installation

1. Download this repository using **Code → Download ZIP** and extract it.
2. Launch **Pace.exe** on 64-bit Windows. Keep the extracted application folder together.
3. If prompted, install the required Python packages. Alternatively, run the following from the project directory:

```bash
python -m pip install -r requirements.txt
python pace.py
```

On macOS or Linux, use `python3` instead of `python` if required. The Windows executable is a launcher, not a bundled Python installation; `Start Pace.vbs` and the direct Python command are alternatives.

### Running a simulation

1. **Connect** to Phoenix using your GT credentials.
2. **Configure** a run by selecting a STAR-CCM+ `.sim` file, simulation workflow, parameters, and compute resources.
3. **Submit** the job to Slurm and monitor it from the Runs page.
4. **Review** convergence histories, solver logs, and available STAR-CCM+ results.
5. **Download** plots, report data, logs, or solved simulations to your computer.

Jobs continue running on Phoenix when you close the application. Passwords are not stored.

## HPC and simulation notes

- The free `embers` queue may preempt jobs. The paid `inferno` queue charges the selected allocation and requires confirmation.
- Recovery requires a usable checkpoint. Enable STAR-CCM+ Auto Save in staged simulation templates.
- Parameter names and units must match the simulation's global parameters. Stage changes must not require remeshing.
- Team-specific RBV Landing and Cruise configurations are available in [examples/presets](examples/presets/). Copy the desired JSON file into [presets](presets/) before selecting it in the application. Verify the settings and matching simulation template before submission.
- Download folders from previous releases are preserved; unverified older partial downloads are not automatically reused.

## Architecture

Pace Manager runs locally and communicates with Phoenix over SSH/SFTP. Computational workloads execute remotely through Slurm and STAR-CCM+.

| Component | Technology |
| --- | --- |
| Local web application | Python, Starlette, Uvicorn |
| Interface and visualization | JavaScript, HTML, CSS, SVG |
| Remote execution and transfers | Paramiko, SSH/SFTP, Slurm |
| Simulation automation | STAR-CCM+ Java macros, Bash |
| Numerical data processing | pandas, NumPy |

The application source is in [pace_app](pace_app/), simulation macros and scripts in [rbv_scripts](rbv_scripts/) and [pace_app/macros](pace_app/macros/), and development tests in [tests](tests/).

## Development and validation

Run the included practice cluster without submitting a real PACE job. In separate terminals:

```bash
python practice/practice_pace.py
```

```bash
python pace.py --practice
```

Sign in using the password `practice`. On Windows, practice mode requires Git for Windows.

Run the Python test suite with:

```bash
python -m unittest discover -s tests
```

Run the JavaScript regression suites with Node.js:

```bash
for test in tests/*.mjs; do node "$test"; done
```

**Current release: v1.0.4.** The latest offline verification passed 67 Python regression tests and five JavaScript suites. Live SSH/Phoenix, STAR-CCM+, and native Windows execution still require acceptance testing. See [FIXES.md](FIXES.md) for the release history and verification scope.

---

Developed by **Sabir Mohammed** for GT Supersonics. RBV staged simulation scripts contributed by **Akash**.
