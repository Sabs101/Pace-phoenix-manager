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
#
# Runs one case per array task, inside <run folder>/case_N. Written by the Pace app.
# If the job is stopped early, recover.sbatch submits it again and it carries on
# from case<N>_checkpoint.sim.

ROOT=${SLURM_SUBMIT_DIR}
ID=${SLURM_ARRAY_TASK_ID}
cd "${ROOT}/case_${ID}" || { echo "ERROR: case folder missing: ${ROOT}/case_${ID}"; exit 1; }

if [ -f case_finished.flag ]; then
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

MACHINEFILE="${TMPDIR:-/tmp}/machinefile.${SLURM_JOB_ID}"
srun -l /bin/hostname | sort -n | awk '{print $2}' > "${MACHINEFILE}"
NP=$(wc -l < "${MACHINEFILE}")

LOG="starccm_${SLURM_JOB_ID}_r${SLURM_RESTART_COUNT:-0}.log"
STAR_PID=""
trap 'echo "Stopped early: time limit, interruption or cancel"; [ -n "${STAR_PID}" ] && kill ${STAR_PID} 2>/dev/null; exit 143' TERM

# The case's full path matters: the macro works in the folder the sim was opened from.
starccm+ -licpath 27100@ugslic2.ecs.gatech.edu -machinefile "${MACHINEFILE}" -np "${NP}" \
  -batch "${ROOT}/PaceCase.java" "$(pwd)/${SIM}" > "${LOG}" 2>&1 &
STAR_PID=$!
wait ${STAR_PID}
STAR_EXIT=$?
rm -f "${MACHINEFILE}"

# STAR-CCM+ can exit 0 after a macro error, so trust the flag the macro writes last.
if [ -f case_finished.flag ]; then
  echo "Case ${ID} finished."
  exit 0
fi
echo "ERROR: case ${ID} did not finish (STAR-CCM+ exit code ${STAR_EXIT}). See ${LOG}."
exit 1
