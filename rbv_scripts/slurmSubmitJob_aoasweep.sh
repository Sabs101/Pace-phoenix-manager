#!/bin/bash
# ----------------SBATCH Parameters----------------- #
#SBATCH --job-name=rbvBaseCaseLanding
#SBATCH --account=paceship-rbp
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=24
#SBATCH --mem-per-cpu=7500M
#SBATCH --time=7:00:00
#SBATCH --qos=embers
# If embers preempts the job and PACE allows requeueing, it restarts by itself and carries on
# from STAR's latest autosave; if not, just resubmit this script (it resumes the same way)
#SBATCH --requeue
# One array task per case; %8 = at most 8 running at once
#SBATCH --array=0-0%8
#SBATCH --output=Results/case_%a/slurm-%A_%a.out
#SBATCH --mail-type=BEGIN,END,FAIL
#SBATCH --mail-user=you@gatech.edu

# PACE_ATTEMPT_V1
echo "PACE_ATTEMPT job=${SLURM_JOB_ID:-unknown} restart=${SLURM_RESTART_COUNT:-0}"

set -o pipefail
SECONDS=0   # stopwatch, reported at the end

# Go to this task's case folder
cd "${SLURM_SUBMIT_DIR}/Results/case_${SLURM_ARRAY_TASK_ID}" || exit 1
exec 8>.pace_solver.lock
flock -n 8 || { echo "Another solver is already running in this case"; exit 1; }

# ----------------Print Some Info------------------- #
echo Running on host `hostname`
echo Using the following nodes: ${SLURM_JOB_NODELIST}
echo This job has allocated ${SLURM_NTASKS} cores

# -----------------Load Modules--------------------- #
module load starccmplus/20.02 || exit 1

# STAR needs a writable home folder for its settings. Pointing it at the submit
# folder works for everyone, including accounts whose PACE home is missing.
export HOME=${SLURM_SUBMIT_DIR}/.starhome
mkdir -p "$HOME" || exit 1

# -------------Environment Variables---------------- #
MACROFILE=${SLURM_SUBMIT_DIR}/mainScript.java
SIMFILE=${SLURM_SUBMIT_DIR}/Results/case_${SLURM_ARRAY_TASK_ID}/case${SLURM_ARRAY_TASK_ID}.sim

# ---------------Resume or start fresh-------------- #
# This script and run.java save nothing themselves: they rely on STAR's own Auto Save, which
# is switched on inside the sim and writes <simname>_1@<iteration>.sim next to it. If such
# files exist, load the one with the highest iteration number instead of the template and
# tell mainScript.java (via resume.flag) to skip the parameter update, preflight and mesh.
CASEDIR=$(pwd)
if [ -f case_finished.flag ]; then
  if [ ! -s "case${SLURM_ARRAY_TASK_ID}_solved.sim" ]; then
    echo "ERROR: completion marker exists but solved simulation is missing; verify the case manually."
    exit 1
  fi
  echo "This case already finished (case_finished.flag exists); nothing to do."
  echo "To run it again, delete case_finished.flag, resume.flag and the *@*.sim autosave files in $CASEDIR"
  exit 0
fi
rm -f resume.flag
RESUMED=0
# one line per autosave: "<iteration> <modified time> <path>", highest iteration (then newest) first
AUTOSAVES=$(for f in "$CASEDIR"/*@*.sim; do
  [ -f "$f" ] || continue
  b=$(basename "$f" .sim)
  it=${b##*@}
  case "$it" in ''|*[!0-9]*) continue ;; esac
  echo "$((10#$it)) $(stat -c %Y "$f") $f"
done | sort -k1,1nr -k2,2nr)
if [ -n "$AUTOSAVES" ]; then
  read -r CKPT_ITER _ CKPT <<< "$(echo "$AUTOSAVES" | sed -n 1p)"
  # A newly interrupted save may be empty or much smaller than the prior one.
  # Never delete or rename checkpoint candidates; keep them for manual fallback.
  if [ "$(echo "$AUTOSAVES" | wc -l)" -ge 2 ]; then
    read -r PREV_ITER _ PREV <<< "$(echo "$AUTOSAVES" | sed -n 2p)"
    SIZE_NEW=$(stat -c %s "$CKPT"); SIZE_PREV=$(stat -c %s "$PREV")
    if [ "$SIZE_NEW" -lt $((SIZE_PREV * 9 / 10)) ] && [ -s "$PREV" ]; then
      echo "WARNING: newest autosave looks incomplete; using previous autosave $(basename "$PREV")"
      CKPT=$PREV; CKPT_ITER=$PREV_ITER
    fi
  fi
  if [ ! -s "$CKPT" ]; then
    echo "ERROR: autosave is empty; refusing to start fresh"
    exit 1
  fi
  SIMFILE=$CKPT
  echo "iterations=$CKPT_ITER" > resume.flag
  RESUMED=1
  echo "RESUMING from autosave $(basename "$CKPT") (iteration $CKPT_ITER)"
fi
if [ -f progress.txt ] || ls ckpt_*.sim > /dev/null 2>&1; then
  echo "NOTE: progress.txt and ckpt_*.sim (from an older version of these scripts) are no longer used; they can be deleted."
fi

# -------------Generate Machine File---------------- #
# PACE_SHARED_MACHINEFILE_V1
# Keep the hostname list on shared scratch, not a compute node's local /tmp.
pace_make_machinefile() {
  # PACE_SLURM_MEMORY_V1
  # CPU jobs request --mem-per-cpu. A nested sbatch can inherit a watcher's
  # per-node memory variable; keep the allocated CPU setting, not the stale one.
  # If Slurm supplied only a per-node allocation, retain it. Never change SBATCH
  # requests or the actual allocation.
  if [ -n "${SLURM_MEM_PER_CPU:-}" ]; then
    unset SLURM_MEM_PER_NODE SLURM_MEM_PER_GPU
  else
    unset SLURM_MEM_PER_CPU SLURM_MEM_PER_GPU
  fi
  local expected="${SLURM_NTASKS:-}" 
  if ! [[ "$expected" =~ ^[1-9][0-9]*$ ]]; then
    echo "ERROR: invalid SLURM_NTASKS; cannot build machinefile" >&2
    return 1
  fi
  MACHINEFILE=$(mktemp "$(pwd -P)/.pace_machinefile.${SLURM_JOB_ID}.${SLURM_RESTART_COUNT:-0}.XXXXXX") || {
    echo "ERROR: cannot create shared machinefile in the case directory" >&2; return 1;
  }
  if ! (set -o pipefail; timeout 120 srun --ntasks="$expected" -l /bin/hostname |
       LC_ALL=C sort -n | awk -v expected="$expected" '
         NF != 2 || $1 != (NR-1) ":" || $2 !~ /^[A-Za-z0-9_.-]+$/ { bad=1 }
         { print $2 }
         END { if (bad || NR != expected) exit 1 }
       ' > "$MACHINEFILE"); then
    echo "ERROR: machinefile generation failed; expected $expected Slurm ranks" >&2
    rm -f -- "$MACHINEFILE"
    return 1
  fi
  NP=$(wc -l < "$MACHINEFILE")
  echo "Shared machinefile: $MACHINEFILE ($NP ranks)"
}
pace_cleanup_machinefile() { [ -z "${MACHINEFILE:-}" ] || rm -f -- "$MACHINEFILE"; }
trap pace_cleanup_machinefile EXIT
pace_make_machinefile || exit 1

# ----------------Sanity Checks--------------------- #
# Say so in this job's .out file if something basic is missing
if ! command -v starccm+ > /dev/null 2>&1; then echo "ERROR: starccm+ not found after 'module load'"; exit 1; fi
if [ ! -f "$MACROFILE" ]; then echo "ERROR: macro not found: $MACROFILE"; exit 1; fi
if [ ! -f "$SIMFILE" ];   then echo "ERROR: sim file not found: $SIMFILE"; exit 1; fi
if [ ! -s "$SIMFILE" ];   then echo "ERROR: sim file is empty: $SIMFILE"; exit 1; fi
# An empty or missing macro (a failed upload or edit) only shows up in STAR as
# "ClassNotFoundException", sometimes after the mesh has already been built
for m in mainScript run mesh UpdateParamsaoasweep ExportReportsParams hardcopyPlots; do
  if [ ! -s "${SLURM_SUBMIT_DIR}/${m}.java" ]; then
    echo "ERROR: ${m}.java is missing or empty (0 bytes) in ${SLURM_SUBMIT_DIR}: re-copy it, then resubmit"
    ls -l "${SLURM_SUBMIT_DIR}/${m}.java" 2>&1
    exit 1
  fi
done

# ----------------Execute Script-------------------- #
LOG=starccm_${SLURM_JOB_ID}_r${SLURM_RESTART_COUNT:-0}.log   # one log per (re)start, so a requeued job doesn't overwrite its first log

# SLURM sends SIGTERM when the time limit is hit or the job is cancelled. Run STAR in the
# background and wait, so this script can say so in the .out file when that happens.
STAR_PID=""
trap 'echo "Interrupted; checkpoint recovery is handled by Slurm or Pace."; [ -z "$STAR_PID" ] || kill "$STAR_PID" 2>/dev/null; exit 143' TERM

starccm+ -licpath 27100@ugslic2.ecs.gatech.edu -machinefile "$MACHINEFILE" -np "$NP" -batch "$MACROFILE" "$SIMFILE" > "$LOG" 2>&1 &
STAR_PID=$!
wait $STAR_PID
STAR_EXIT=$?

# ----------------Report What Happened-------------- #
# STAR's own output goes to $LOG; summarize it here so this .out file says why a case
# stopped. mainScript.java prints "Staged run finished" only when the run completed,
# so its absence means the case did not finish, whatever the exit code says.
echo
echo "================ STAR-CCM+ summary ================"
echo "starccm+ exit code: ${STAR_EXIT}   (elapsed: ${SECONDS}s)"
echo "full log: $(pwd)/${LOG}"
echo "--- progress markers ---"
grep -E "SETTING USER PARAMETERS|WARNING|PREFLIGHT|RESUM|Found SST|Constitutive Option ->|=== STAGE|Staged run finished|Saving solved sim|Saved plot|Skipped" "$LOG" | head -60
echo "--- last progress / newest autosave ---"
grep -E "\[progress\]" "$LOG" | tail -n 2
ls -lt *@*.sim 2>/dev/null | head -n 1
if [ "${STAR_EXIT}" -eq 0 ] && [ -f case_finished.flag ] && [ -s "case${SLURM_ARRAY_TASK_ID}_solved.sim" ]; then
  echo "RESULT: run completed"
else
  echo "RESULT: FAILED - the run did not complete"
  echo "(If it was preempted or timed out, resubmit: it continues from STAR's newest autosave.)"
  # STAR can exit 0 after a macro error; make SLURM see a failure anyway (so --mail-type=FAIL fires)
  if [ ${STAR_EXIT} -eq 0 ]; then STAR_EXIT=1; fi
  echo "--- error lines ---"
  grep -n -iE "error|exception|caused by|could not|cannot|license|not found" "$LOG" | head -40
  echo "--- last 40 lines of the log ---"
  tail -n 40 "$LOG"
fi
echo "==================================================="
exit ${STAR_EXIT}
