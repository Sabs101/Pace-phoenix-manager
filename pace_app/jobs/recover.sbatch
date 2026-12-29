# PACE_RECOVER_V2
# A tiny helper job, one per case. Slurm starts it when the case's job ends for any reason.
# If the case was interrupted, it sends the case back in to carry on from its newest save;
# if Slurm already put the case back in the queue, it goes on watching. Then it exits.
# Arguments: <job id>_<case> <case>
set -eu
cd "$SLURM_SUBMIT_DIR"
parent=$1; c=$2; d="case_$c"
exec 9>"$d/.pace_recovery.lock"
flock -w 60 9 || exit 1

# This run's solver jobs that are queued or running, as "id state".
solvers() {
  local q
  q=$(squeue -h -r -u "$USER" -o '%i|%T|%Z|%j') || return 1
  printf '%s\n' "$q" | awk -F'|' -v d="$PWD" '$3==d && $4!="pace-recover" && $4!="pace-rbv-recovery" {print $1, $2}'
}
watch() {  # start another helper when job $1 ends
  if sbatch --dependency="afterany:$1" --array="$c" @@WATCHER@@ "$1" "$c" > /dev/null; then rm -f "$d/.pace_watcher_missing"
  else touch "$d/.pace_watcher_missing"; return 1; fi
}

# How did the case's job end? Slurm's records can lag a few seconds behind.
state=""
for attempt in $(seq 1 40); do
  if live=$(solvers); then
    if printf '%s\n' "$live" | grep -q "^$parent "; then
      echo "Slurm put $parent back in the queue itself; still watching it"
      watch "$parent"; exit
    fi
    state=$(sacct -X -n -P -j "$parent" -o JobID,State | awk -F'|' -v id="$parent" '$1==id {print $2; exit}') || state=""
    state=${state%% *}; state=${state%+}
    case "$state" in PREEMPTED|TIMEOUT|NODE_FAIL|COMPLETED|FAILED|CANCELLED|OUT_OF_MEMORY|BOOT_FAIL|DEADLINE) break;; esac
  fi
  state=""
  sleep 5
done
[ -n "$state" ] || { touch "$d/.pace_watcher_missing"; echo "Couldn't find out how $parent ended"; exit 1; }

# One action at a time per run: helpers and the app share this lock.
exec 7>.pace_control.lock
flock -w 240 7 || { touch "$d/.pace_watcher_missing"; exit 1; }

# A recovered case is a job of its own, outside the original array's %limit, so
# lower the array's share while recovered cases are around, and raise it again after.
limit=@@AT_ONCE@@
share() {
  local live extra=0 arrays="" room a id st
  live=$(solvers) || return 0
  while read -r id st; do
    [ -n "$id" ] || continue
    if [ -e ".pace_recovered_${id%%_*}" ]; then extra=$((extra+1))
    elif [ "$st" = PENDING ]; then case " $arrays " in *" ${id%%_*} "*) ;; *) arrays="$arrays ${id%%_*}";; esac; fi
  done <<< "$live"
  room=$((limit-extra)); [ "$room" -ge 1 ] || room=1
  for a in $arrays; do scontrol update JobId="$a" ArrayTaskThrottle="$room" || true; done
}
# If the run is already at its limit, wait for one running case that no other recovery waits for.
slot() {
  local live busy=0 pick="" id st
  live=$(solvers) || return 0
  while read -r id st; do
    [ -n "$id" ] || continue
    if [ "$st" = PENDING ]; then [ -e ".pace_recovered_${id%%_*}" ] || continue
    else [ -e ".pace_claimed_$id" ] || pick=${pick:-$id}; fi
    busy=$((busy+1))
  done <<< "$live"
  if [ "$busy" -ge "$limit" ] && [ -n "$pick" ]; then touch ".pace_claimed_$pick"; echo "--dependency=afterany:$pick"; fi
}

case "$state" in PREEMPTED|TIMEOUT|NODE_FAIL|BOOT_FAIL) ;; *) share; echo "Nothing to recover: $parent $state"; exit 0;; esac
[ ! -f "$d/case_finished.flag" ] || exit 0

# Leave it alone if someone pressed Stop, or a newer attempt exists.
for flag in ".pace_stop_all" ".pace_stop_case_$c"; do
  if [ -e "$flag" ] && [ "$flag" -nt "$d/.pace_recovery_start" ]; then exit 0; fi
done
for id in "$parent" "${parent%%_*}"; do [ ! -e ".pace_stop_$id" ] || exit 0; done
[ ! -e "$d/.pace_submit_pending" ] || { echo "Previous submission not confirmed"; exit 0; }
if [ -f "$d/.pace_last_job" ] && [ "$(cat "$d/.pace_last_job")" != "$parent" ]; then echo "A newer attempt already exists"; exit 0; fi
live=$(solvers) || { touch "$d/.pace_watcher_missing"; exit 1; }
if printf '%s\n' "$live" | grep -q "_$c "; then exit 0; fi

# Interruptions are normal on the free queue, so what counts is progress: a case is given
# up only after @@STUCK@@ tries in a row without a new save, or @@TRIES@@ tries in all.
save=$(find "$d" -maxdepth 1 -type f -size +0c \( -name 'case*_checkpoint.sim' -o -name '*@*.sim' \) ! -name 'saving_*' -printf '%T@ %f\n' | sort -nr | head -n 1)
if [ -z "$save" ] && [ "@@NEEDS_SAVE@@" = 1 ]; then echo "No usable autosave; manual recovery required"; exit 0; fi
n=$(cat "$d/resubmit_count" 2>/dev/null || echo 0)
stuck=0
if [ -f "$d/.pace_progress" ] && [ "$(sed -n 2p "$d/.pace_progress")" = "$save" ]; then stuck=$(( $(sed -n 1p "$d/.pace_progress") + 1 )); fi
if [ "$stuck" -ge @@STUCK@@ ] || [ "$n" -ge @@TRIES@@ ]; then echo "Retry limit reached: $n tries, $stuck without a new save"; exit 0; fi

@@CLEAN_SUBMIT_ENV@@
wait_for=$(slot)
touch "$d/.pace_submit_pending"
new=$(sbatch --parsable --array="$c" $wait_for @@SCRIPT@@)
new=${new%%;*}
[[ "$new" =~ ^[0-9]+$ ]] || exit 1
printf '%s\n' "${new}_$c" > "$d/.pace_last_job.new"
mv -f "$d/.pace_last_job.new" "$d/.pace_last_job"
rm -f "$d/.pace_submit_pending"
printf '%s\n%s\n' "$stuck" "$save" > "$d/.pace_progress"
printf '%s\n' "$((n+1))" > "$d/resubmit_count"
touch ".pace_recovered_$new"
echo "Recovery $((n+1)): $parent -> ${new}_$c, from ${save#* }"
share
watch "${new}_$c"
