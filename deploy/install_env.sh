# Sourced by deploy/backup.sh and deploy/restore.sh.
#
# An install keeps its database address, with its own random password, in one file only its owner
# can read (~/.config/osiris/install.env). An address still exported by an old shell or an old
# settings file carries the public password of the same port, which the database refuses by now:
# then the file wins. `osiris_prefer_install_env fallback` also takes the file's address when nothing
# is exported (only for what changes nothing, like a backup; a restore always needs to be told).
osiris_prefer_install_env() {
  local file="${OSIRIS_INSTALL_ENV:-$HOME/.config/osiris/install.env}" url have mine
  [ -r "$file" ] || return 0
  url="$(grep -m1 '^DATABASE_URL=' "$file" | cut -d= -f2-)" || true
  [ -n "$url" ] || return 0
  have="${DATABASE_URL:-}"
  if [ -z "$have" ]; then
    [ "${1:-}" = "fallback" ] && export DATABASE_URL="$url"
    return 0
  fi
  case "$have" in
    postgresql://osiris:osiris@127.0.0.1:*)
      mine="${url#*@}"; have="${have#*@}"
      if [ "${mine%%/*}" = "${have%%/*}" ] && [ "${url#postgresql://osiris:osiris@}" = "$url" ]; then
        export DATABASE_URL="$url"
      fi ;;
  esac
}
