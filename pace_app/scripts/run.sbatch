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
