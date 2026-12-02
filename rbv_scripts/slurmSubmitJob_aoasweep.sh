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
#SBATCH --mail-user=you@gatech.edu   # replaced by the app with your email

SECONDS=0   # stopwatch, reported at the end

# Go to this task's case folder
cd ${SLURM_SUBMIT_DIR}/Results/case_${SLURM_ARRAY_TASK_ID}

# ----------------Print Some Info------------------- #
echo Running on host `hostname`
echo Using the following nodes: ${SLURM_JOB_NODELIST}
echo This job has allocated ${SLURM_NTASKS} cores

# -----------------Load Modules--------------------- #
module load starccmplus/20.02

# STAR needs a writable home folder for its settings. Pointing it at the submit
# folder works for everyone, including accounts whose PACE home is missing.
export HOME=${SLURM_SUBMIT_DIR}/.starhome
mkdir -p $HOME

# -------------Environment Variables---------------- #
MACROFILE=${SLURM_SUBMIT_DIR}/mainScript.java
SIMFILE=${SLURM_SUBMIT_DIR}/Results/case_${SLURM_ARRAY_TASK_ID}/case${SLURM_ARRAY_TASK_ID}.sim

# ---------------Resume or start fresh-------------- #
# This script and run.java save nothing themselves: they rely on STAR's own Auto Save, which
# is switched on inside the sim and writes <simname>_1@<iteration>.sim next to it. If such
# files exist, load the one with the highest iteration number instead of the template and
# tell mainScript.java (via resume.flag) to skip the parameter update, preflight and mesh.
CASEDIR=$(pwd)

# -------------Automatic resubmission--------------- #
# embers preempts jobs (on Phoenix usually after about 2 h). When this job is stopped by
# preemption or the time limit, the TERM trap further down resubmits this case, and the new job
# continues from the newest autosave. A cancel made with the PACE app's Terminate buttons writes
# a stop file first, so a job cancelled on purpose is never resubmitted.
# To stop a case for good from a terminal:  touch <scratch>/.pace_stop_<jobid>   then  scancel <jobid>
MAX_RESUBMITS=10
resubmit_case() {
  if [ -f "$CASEDIR/case_finished.flag" ]; then return; fi
  for d in "${SLURM_SUBMIT_DIR}" "$(dirname "${SLURM_SUBMIT_DIR}")"; do
    for id in "${SLURM_JOB_ID}" "${SLURM_ARRAY_JOB_ID}" "${SLURM_ARRAY_JOB_ID}_${SLURM_ARRAY_TASK_ID}"; do
      if [ -n "$id" ] && [ -e "$d/.pace_stop_$id" ]; then
        echo "AUTO-RESUBMIT: skipped (found .pace_stop_$id: the job was cancelled on purpose)"; return
      fi
    done
    if [ -n "$(find "$d" -maxdepth 1 -name .pace_stop_all -mmin -15 2>/dev/null)" ]; then
      echo "AUTO-RESUBMIT: skipped (all jobs were cancelled on purpose in the last 15 min)"; return
    fi
  done
  local n out script
  n=$(cat "$CASEDIR/resubmit_count" 2>/dev/null || echo 0)
  if [ "$n" -ge "$MAX_RESUBMITS" ]; then
    echo "AUTO-RESUBMIT: skipped (already resubmitted $n times; submit again by hand to keep going)"; return
  fi
  script=$(scontrol show job "${SLURM_JOB_ID}" 2>/dev/null | sed -n 's/.*Command=\([^ ]*\).*/\1/p' | head -n 1)
  if [ ! -f "$script" ]; then script=${SLURM_SUBMIT_DIR}/rbv_run.sbatch; fi
  if [ ! -f "$script" ]; then echo "AUTO-RESUBMIT: skipped (job script not found)"; return; fi
  if out=$(cd "${SLURM_SUBMIT_DIR}" && sbatch --array="${SLURM_ARRAY_TASK_ID}" "$script" 2>&1); then
    echo $((n + 1)) > "$CASEDIR/resubmit_count"
    echo "AUTO-RESUBMIT $((n + 1))/${MAX_RESUBMITS}: $out (it continues from the newest autosave)"
  else
    echo "AUTO-RESUBMIT failed: $out"
  fi
}
if [ -f case_finished.flag ]; then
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
  # If the job was killed while STAR was writing the newest autosave, that file is cut short:
  # then the previous autosave (STAR keeps two) is the one to use.
  if [ "$(echo "$AUTOSAVES" | wc -l)" -ge 2 ]; then
    read -r PREV_ITER _ PREV <<< "$(echo "$AUTOSAVES" | sed -n 2p)"
    SIZE_NEW=$(stat -c %s "$CKPT"); SIZE_PREV=$(stat -c %s "$PREV")
    if [ "$SIZE_NEW" -lt $((SIZE_PREV * 9 / 10)) ]; then
      echo "WARNING: the newest autosave $(basename "$CKPT") (iteration $CKPT_ITER) is only $SIZE_NEW bytes against $SIZE_PREV for $(basename "$PREV"): it looks incomplete, using the previous one"
      CKPT=$PREV; CKPT_ITER=$PREV_ITER
    fi
  fi
  if [ -s "$CKPT" ]; then
    SIMFILE=$CKPT
    echo "iterations=$CKPT_ITER" > resume.flag
    RESUMED=1
    echo "RESUMING from autosave $(basename "$CKPT") (iteration $CKPT_ITER)"
    # Tidy up so the folder doesn't fill with 7+ GB sims: keep the file being resumed and the next
    # older autosave (a fallback); delete the rest. A newer file that looked incomplete is only
    # renamed (.incomplete), never deleted.
    seen=0; fb=0
    while read -r it _ f; do
      if [ "$f" = "$CKPT" ]; then seen=1; continue; fi
      if [ $seen -eq 0 ]; then
        mv "$f" "$f.incomplete" && echo "NOTE: renamed the incomplete $(basename "$f") to $(basename "$f").incomplete (delete it when you like)"
      elif [ $fb -eq 0 ]; then
        fb=1; echo "keeping $(basename "$f") (iteration $it) as a fallback"
      else
        rm -f "$f" && echo "removed $(basename "$f") (iteration $it): older autosave, not needed"
      fi
    done <<< "$AUTOSAVES"
  else
    echo "WARNING: the newest autosave $(basename "$CKPT") is empty; starting from the template instead"
  fi
fi
if [ -f progress.txt ] || ls ckpt_*.sim > /dev/null 2>&1; then
  echo "NOTE: progress.txt and ckpt_*.sim (from an older version of these scripts) are no longer used; they can be deleted."
fi

# -------------Generate Machine File---------------- #
MACHINEFILE="${TMPDIR}/machinefile.${SLURM_JOB_ID}"
srun -l /bin/hostname | sort -n | awk '{print $2}' > ${MACHINEFILE}
echo Machine file written to ${MACHINEFILE}
SLURM_NTASKS=$(wc -l < ${MACHINEFILE})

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
trap 'echo; echo "RESULT: FAILED - job received SIGTERM (time limit reached, preempted, or cancelled) after ${SECONDS}s"; echo "Latest autosaves:"; ls -lt *@*.sim 2>/dev/null | head -n 2 || true; echo "--- last 30 lines of the log ---"; tail -n 30 "$LOG"; resubmit_case; [ -n "$STAR_PID" ] && kill $STAR_PID 2>/dev/null; exit 143' TERM

starccm+ -licpath 27100@ugslic2.ecs.gatech.edu -machinefile ${MACHINEFILE} -np ${SLURM_NTASKS} -batch $MACROFILE $SIMFILE > $LOG 2>&1 &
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
if [ ${STAR_EXIT} -eq 0 ] && grep -q "Staged run finished" "$LOG"; then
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
