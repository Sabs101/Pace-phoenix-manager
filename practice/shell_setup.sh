# Loaded by every practice shell: puts the pretend Slurm and STAR-CCM+ first.
case ":$PATH:" in *":$PRACTICE_BIN:"*) ;; *) export PATH="$PRACTICE_BIN:/usr/bin:$PATH" ;; esac
module() { :; }
export -f module
# The real home/scratch link on PACE; Windows needs special rights for links, so answer directly.
readlink() {
  if [ "$1" = "-f" ] && [ "$2" = "$HOME/scratch" ]; then echo "${HOME%/home}/scratch"; else command readlink "$@"; fi
}
export -f readlink
