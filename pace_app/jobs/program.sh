# Runs a team's own shell or Python script inside the case folder, as if it had been submitted there.
# Whatever it does with STAR-CCM+ is also copied into the log the app reads for its live plots.
pace_start_program() {
  export PACE_LOG="$CASEDIR/$LOG" PACE_OLD_ENV="${BASH_ENV:-}" SLURM_SUBMIT_DIR="$CASEDIR"
  export MACHINEFILE NP
  mkdir -p Results .pace_bin
  [ -e "Results/case_${SLURM_ARRAY_TASK_ID}" ] || ln -s .. "Results/case_${SLURM_ARRAY_TASK_ID}"
  for name in @@INPUTS@@; do [ -e "$name" ] || ln -s "case${SLURM_ARRAY_TASK_ID}.sim" "$name"; done
  : > "$PACE_LOG"; touch .pace_program_started
  case "$MACROFILE" in
    *.py)
      PACE_STAR=$(command -v starccm+); export PACE_STAR
      printf '%s\n' '#!/bin/bash' '"$PACE_STAR" "$@" 2>&1 | tee -a "$PACE_LOG"' 'exit ${PIPESTATUS[0]}' > .pace_bin/starccm+
      chmod +x .pace_bin/starccm+
      PATH="$CASEDIR/.pace_bin:$PATH" python3 "$CASEDIR/$PROGRAM" ;;
    *)
      cat > .pace_bin/env <<'PACE_ENV'
[ -z "$PACE_OLD_ENV" ] || . "$PACE_OLD_ENV"
starccm+() { command starccm+ "$@" 2>&1 | tee -a "$PACE_LOG"; return ${PIPESTATUS[0]}; }
PACE_ENV
      BASH_ENV="$CASEDIR/.pace_bin/env" bash "$CASEDIR/$PROGRAM" ;;
  esac
}
# The app needs one result with a known name: the newest .sim the script saved.
pace_collect_result() {
  local solved="case${SLURM_ARRAY_TASK_ID}_solved.sim" newest
  echo "saving" > pace_stage.txt
  if [ ! -s "$solved" ] || [ ! "$solved" -nt .pace_program_started ]; then
    newest=$(find . -maxdepth 3 -name '*.sim' -type f -size +0c -newer .pace_program_started ! -name 'saving_*' -printf '%T@ %p\n' | sort -nr | head -n 1 | cut -d' ' -f2-)
    if [ -z "$newest" ]; then echo "ERROR: the team script ended without saving a .sim file"; return 1; fi
    echo "Result: $newest"
    ln -f "$newest" "$solved" 2>/dev/null || cp "$newest" "$solved" || return 1
  fi
  echo "finished" > pace_stage.txt
  touch case_finished.flag
}
