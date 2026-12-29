#!/bin/bash
#SBATCH --job-name=@@JOB@@
#SBATCH --account=@@ACCOUNT@@
#SBATCH --qos=@@QOS@@
#SBATCH --nodes=@@NODES@@
#SBATCH --ntasks-per-node=@@NTASKS@@
#SBATCH --mem-per-cpu=@@MEM@@M
#SBATCH --time=@@WALLTIME@@
#SBATCH --array=@@ARRAY@@
#SBATCH --requeue
#SBATCH --output=case_%a/slurm-%A_%a.out
#SBATCH --mail-type=END,FAIL
#SBATCH --mail-user=@@EMAIL@@

# PACE_ATTEMPT_V1
echo "PACE_ATTEMPT job=${SLURM_JOB_ID:-unknown} restart=${SLURM_RESTART_COUNT:-0}"
#
# Runs one case per array task, inside <run folder>/case_N. Written by the Pace app.
# If the job is stopped early, recover.sbatch submits it again and it carries on
# from case<N>_checkpoint.sim.

# PaceCase.java uses these to save just before the job can be interrupted or runs out of time.
export PACE_STARTED=$(date +%s) PACE_ENDS=0
limit=$(squeue -h -j "${SLURM_JOB_ID:-0}" -o %e 2>/dev/null | head -n 1) || limit=""
[ -z "$limit" ] || PACE_ENDS=$(date -d "$limit" +%s 2>/dev/null || echo 0)

ROOT=${SLURM_SUBMIT_DIR}
ID=${SLURM_ARRAY_TASK_ID}
cd "${ROOT}/case_${ID}" || { echo "ERROR: case folder missing: ${ROOT}/case_${ID}"; exit 1; }
exec 8>.pace_solver.lock
flock -n 8 || { echo "Another solver is already running in this case"; exit 1; }

if [ -f case_finished.flag ]; then
  if [ ! -s "case${ID}_solved.sim" ] && [ ! -s "case${ID}_meshed.sim" ]; then
    echo "ERROR: completion marker exists but saved simulation is missing or empty"
    exit 1
  fi
  echo "This case already finished; nothing to do."
  exit 0
fi

echo "Case ${ID} on $(hostname), ${SLURM_NTASKS} cores"
module load @@MODULE@@

# STAR-CCM+ needs a writable home folder, and some PACE accounts have none.
export HOME="${ROOT}/.starhome"
mkdir -p "${HOME}"

if ! command -v starccm+ > /dev/null 2>&1; then
  echo "ERROR: starccm+ not found after 'module load @@MODULE@@'"
  exit 1
fi

# Carry on from the last checkpoint if there is one, otherwise start from the uploaded sim.
if [ -s "case${ID}_checkpoint.sim" ]; then
  SIM="case${ID}_checkpoint.sim"
  # Native run() is blocking. For this opt-in mode, prefer STAR's own autosaves
  # over Pace's pre-solve checkpoint. Do not touch other workflows or delete saves.
  if grep -qx 'use_file_stopping=true' pace_case.properties 2>/dev/null; then
    autosaves=$(for f in *@*.sim; do
      [[ -f "$f" && -s "$f" && ! "$f" -ot "$SIM" ]] || continue
      it=${f%.sim}; it=${it##*@}
      [[ "$it" =~ ^[0-9]{1,10}$ ]] || continue
      printf '%s %s %s\n' "$((10#$it))" "$(stat -c %Y -- "$f")" "$f"
    done | LC_ALL=C sort -k1,1nr -k2,2nr)
    if [ -n "$autosaves" ]; then
      read -r it _ newest <<< "$(printf '%s\n' "$autosaves" | sed -n '1p')"
      read -r prev_it _ previous <<< "$(printf '%s\n' "$autosaves" | sed -n '2p')"
      # Match the staged workflow's incomplete-save heuristic. The mesh-only
      # baseline is the fallback when no plausible native checkpoint is visible.
      reference=${previous:-$SIM}
      if [ "$(stat -c %s -- "$newest")" -lt "$(( $(stat -c %s -- "$reference") * 9 / 10 ))" ] ||
         [ "$(stat -c %s -- "$newest")" -lt "$(( $(stat -c %s -- "$SIM") * 9 / 10 ))" ]; then
        echo "WARNING: newest STAR autosave looks incomplete: $newest"
        if [ -n "$previous" ] && [ "$(stat -c %s -- "$previous")" -ge "$(( $(stat -c %s -- "$SIM") * 9 / 10 ))" ]; then
          SIM=$previous
        fi
      else
        SIM=$newest
      fi
    fi
  fi
  touch pace_resume.flag
  echo "Resuming from ${SIM}"
else
  SIM="case${ID}.sim"
  rm -f pace_resume.flag
fi
if [ ! -s "${SIM}" ]; then
  echo "ERROR: sim file is missing or empty: ${SIM}"
  exit 1
fi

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

LOG="starccm_${SLURM_JOB_ID}_r${SLURM_RESTART_COUNT:-0}.log"
STAR_PID=""
trap 'echo "Stopped early: time limit, interruption or cancel"; [ -n "${STAR_PID}" ] && kill ${STAR_PID} 2>/dev/null; exit 143' TERM

# The case's full path matters: the macro works in the folder the sim was opened from.
starccm+ -licpath 27100@ugslic2.ecs.gatech.edu -machinefile "${MACHINEFILE}" -np "${NP}" \
  -batch "${ROOT}/PaceCase.java" "$(pwd)/${SIM}" > "${LOG}" 2>&1 &
STAR_PID=$!
wait ${STAR_PID}
STAR_EXIT=$?
pace_cleanup_machinefile

# STAR-CCM+ can exit 0 after a macro error, so trust the flag the macro writes last.
if [ -f case_finished.flag ]; then
  echo "Case ${ID} finished."
  exit 0
fi
echo "ERROR: case ${ID} did not finish (STAR-CCM+ exit code ${STAR_EXIT}). See ${LOG}."
exit 1
