#!/bin/sh
# MiqiPet hook launcher: runs hook.py (next to this file) with whatever
# Python is available, forwarding stdin and all arguments.
#
#   uv on PATH          -> uv run hook.py "$@"   (fast, cached, the normal case)
#   else, or when uv could not run it (it found no interpreter and could not fetch one):
#        a real python3 -> python3 hook.py "$@"  (hook.py is stdlib-only, 3.9+)
#   else python / py -3 -> the same (Windows: python.org installs python.exe and py.exe only)
#   else the MiqiPet app -> "$exe" --hook "$@"  (the packaged app runs hook.py with its own Python;
#                          it writes its executable's path to <config dir>/hook-exe on every start)
#   else                -> do nothing
#
# On macOS /usr/bin/python3 is only a placeholder until the Command Line Tools
# are installed, and running it pops up an install dialog in the middle of the
# user's session; `xcode-select -p` succeeding is the sign that a real one is
# there. That check only applies when python3 resolves to /usr/bin/python3: a
# Homebrew / pyenv python3 on PATH works without the Command Line Tools. Agents launched from the Dock (Cursor, the desktop app) often have no
# uv on PATH, which is what the fallback is for. On Windows python3.exe / python.exe
# under ...\Microsoft\WindowsApps are Store placeholders that open the Store (or
# fail with 9009) instead of running anything: skipped the same way.
#
# Always exits 0: a hook's non-zero exit (uv's own errors are 2) would be read
# as "block the action" by synchronous hooks, so the hook configs add `|| true`
# and this script never relies on it.

# No external commands before the interpreter is found: with a bare PATH even
# dirname may be missing. Git Bash on Windows may hand over $0 with backslashes.
case $0 in
  */*|*\\*) dir=${0%[/\\]*} ;;
  *) dir=. ;;
esac
hook="$dir/hook.py"
[ -f "$hook" ] || exit 0

# hook.py itself always exits 0, so anything else from `uv run` is uv not getting as far as running it
if command -v uv >/dev/null 2>&1; then
  uv run "$hook" "$@" && exit 0
fi

# Sets py to the interpreter $1 names when it is a real one
real_python() {
  py=$(command -v "$1" 2>/dev/null) || return 1
  [ -n "$py" ] || return 1
  case $py in
    */WindowsApps/*|*\\WindowsApps\\*) return 1 ;;   # the Microsoft Store placeholder
    /usr/bin/python3)
      # Apple's stub: only real once the Command Line Tools are installed.
      # A Homebrew / pyenv / python.org python3 earlier on PATH is fine as is.
      if [ -x /usr/bin/xcode-select ]; then
        xcode-select -p >/dev/null 2>&1 || return 1
      fi ;;
  esac
  return 0
}

# Sets exe to the executable named on the first line of the file $1, when it is one.
# Shell builtins only (read, printf): no Python here means no guarantee of anything else either
app_from() {
  [ -f "$1" ] || return 1
  exe=
  IFS= read -r exe < "$1" || [ -n "$exe" ] || return 1
  exe=${exe%"$(printf '\r')"}   # Windows writes the line with CRLF
  [ -n "$exe" ] && [ -f "$exe" ] && [ -x "$exe" ]
}

# The packaged MiqiPet app's hook-exe, in its config folder: next to $MIQIPET_CONFIG when set (as in
# hook.py), else ~/.miqipet. Git Bash on Windows sets HOME from the Windows profile; USERPROFILE is
# the same folder as Python's Path.home() there, so it is tried too
packaged_app() {
  if [ -n "$MIQIPET_CONFIG" ]; then
    case $MIQIPET_CONFIG in
      */*|*\\*) app_from "${MIQIPET_CONFIG%[/\\]*}/hook-exe" ;;
      *) app_from hook-exe ;;
    esac
    return
  fi
  { [ -n "$HOME" ] && app_from "$HOME/.miqipet/hook-exe"; } ||
    { [ -n "$USERPROFILE" ] && app_from "$USERPROFILE/.miqipet/hook-exe"; }
}

if real_python python3 || real_python python; then
  "$py" "$hook" "$@" || true
elif real_python py; then
  "$py" -3 "$hook" "$@" || true
elif packaged_app; then
  "$exe" --hook "$@" || true   # runs the hook.py bundled with the app; exits 0, prints nothing
fi
exit 0
