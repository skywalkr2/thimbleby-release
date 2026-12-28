#!/bin/sh
# Installs or updates Thimbleby from a downloaded package file, then tells you how to start.
# Usage: sh install.sh thimbleby-<version>-py3-none-any.whl [constraints.txt]
# Needs uv (the Python package tool). Running it again with a newer file updates the app; workspaces are untouched
# except that an update first copies the records and, if it fails, puts the version and the records back.
# The libraries are the exact versions the release was tested with, from the constraints file that comes with it
# (by default the one beside the package file).
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ] || [ ! -f "$1" ]; then
  echo "Usage: sh install.sh <the downloaded .whl file> [the downloaded constraints.txt]" >&2
  exit 2
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "This needs uv, the Python package tool. Install it from its documentation, open a new terminal, and run this again." >&2
  exit 1
fi
package="$1"
constraints="${2:-$(dirname "$package")/constraints.txt}"
if [ ! -f "$constraints" ]; then
  echo "The constraints file that comes with this release isn't beside the package file. Download constraints.txt from the same release, put it next to the package file, and run this again." >&2
  exit 2
fi
# The packages already installed are kept here, so a failed update can put the one before back.
# The same choice as engine/legacy_names.py: the environment's folder (THIMBLEBY_PACKAGES, else the earlier name
# COCKPIT_PACKAGES), else the per-person folder, or the one an earlier version made when there is no new one.
store="${THIMBLEBY_PACKAGES:-${COCKPIT_PACKAGES:-}}"
if [ -z "$store" ]; then
  store="$HOME/.thimbleby/packages"
  if [ -d "$HOME/.pm-cockpit/packages" ] && [ ! -e "$store" ]; then store="$HOME/.pm-cockpit/packages"; fi
fi
mkdir -p "$store"
before=""
if [ -f "$store/current" ]; then before="$(cat "$store/current" 2>/dev/null | tr -d '[:space:]')"; fi
# The program already installed, which makes the copy of the records first: `thimbleby`, or `cockpit` for a version
# from before the rename. Checking and putting the records back are done by the new program, once it is installed.
installed=""
if command -v thimbleby >/dev/null 2>&1; then installed=thimbleby
elif command -v cockpit >/dev/null 2>&1; then installed=cockpit; fi
had_cockpit=no
if [ -n "$installed" ]; then had_cockpit=yes; fi
name="$(basename "$package")"
# Whether the version before can be put back: its package and its constraints file are both kept, and can be read.
whole() { [ -f "$1" ] && [ -r "$1" ] && [ -s "$1" ]; }
way_back() { [ -n "$before" ] && whole "$store/$before" && whole "$store/$before.constraints.txt"; }
version=""
if [ "$had_cockpit" = yes ] && [ -z "$before" ] && [ -n "$(find "$store" \( -name '*.whl' -o -name '*.whl.constraints.txt' \) 2>/dev/null | head -n 1)" ]; then
  # Packages, or what is left of one, are kept here, but which one is installed isn't noted any more. The same
  # version's own package may be installed over it: that writes the note again.
  version="$(uv tool list 2>/dev/null | awk '$1 == "thimbleby" || $1 == "pm-cockpit" { print $2; exit }')"
  version="${version#v}"
  case "$name" in
    *-"${version:-none}"-*) ;;
    *)
      echo "Nothing was changed: $store doesn't say any more which version you have, so a failed update couldn't be undone. Download the package file and the constraints.txt of the version you have (${version:-thimbleby --version shows it}) from its release and run this with them first, then run it again with the newer file." >&2
      exit 1
      ;;
  esac
fi
if [ "$had_cockpit" = yes ] && [ -n "$before" ] && [ "$before" != "$name" ] && ! way_back; then
  echo "Nothing was changed: the files of the version you have ($before) aren't kept any more or can't be read, so a failed update couldn't be undone. Download $before and its constraints.txt from that version's release and run this with them first, then run it again with the newer file." >&2
  exit 1
fi

if [ "$had_cockpit" = yes ]; then
  version="$(uv tool list 2>/dev/null | awk '$1 == "thimbleby" || $1 == "pm-cockpit" { print $2; exit }')"
  if ! "$installed" update-step backup --version "${version:-unknown}"; then
    echo "Nothing was changed: the copy of your records made first couldn't be made, or the app is open. Close it, then run this again." >&2
    exit 1
  fi
fi

# The new package is copied before it is installed: without it, the next update would have no way back to it. It takes its
# place among the kept ones only once it works, so the one kept before stays whole, also under the same name.
forget() { rm -f "$store/$name.part" "$store/$name.constraints.txt.part" "$store/current.part" || true; }
if ! { cp "$package" "$store/$name.part" && cp "$constraints" "$store/$name.constraints.txt.part"; }; then
  forget
  echo "Nothing was changed: the package file couldn't be copied to $store. Make room there, or see that you may write to it, then run this again." >&2
  exit 1
fi

checked=no
if uv tool install --force --python 3.12 --constraints "$constraints" "$package" \
  && { [ "$had_cockpit" = no ] || { checked=yes; thimbleby update-step check; }; }; then
  if ! { echo "$name" > "$store/current.part" && mv -f "$store/$name.part" "$store/$name" \
    && mv -f "$store/$name.constraints.txt.part" "$store/$name.constraints.txt" && mv -f "$store/current.part" "$store/current"; }; then
    echo "The new version is installed and works, but its files couldn't be kept in $store, so the next update can't go back to it. Run this again once you may write there." >&2
    exit 1
  fi
  # A copy installed before the package was renamed is a second tool with the same commands. Its folder is removed here
  # directly, because `uv tool uninstall` would also remove the commands the new copy now owns.
  tool_dir="$(uv tool dir 2>/dev/null || true)"
  if [ -n "$tool_dir" ] && [ -d "$tool_dir/pm-cockpit" ]; then rm -rf "$tool_dir/pm-cockpit"; fi
else
  echo "The update didn't work, so it was not kept." >&2
  if [ "$checked" = yes ]; then
    restored=0
    thimbleby update-step restore || restored=$?
    case "$restored" in
      0) echo "Put back the copy of your records made before updating." >&2 ;;
      3) ;; # there is no workspace, so there were no records to copy
      *) echo "The copy of your records was NOT put back; the line above says why. It is kept." >&2 ;;
    esac
  fi
  if [ "$had_cockpit" = yes ]; then
    if way_back; then
      echo "Putting back the version you had ($before)." >&2
      if uv tool install --force --python 3.12 --constraints "$store/$before.constraints.txt" "$store/$before" >/dev/null; then
        echo "The version you had is back." >&2
      else
        echo "The version you had was NOT put back. Its files are kept: run this script with $store/$before $store/$before.constraints.txt" >&2
      fi
    else
      echo "The version you had was NOT put back: its package file was never kept. Download it from its release and run this with it." >&2
    fi
  fi
  forget
  exit 1
fi
uv tool update-shell >/dev/null 2>&1 || true
echo
echo "Installed. Open a new terminal, then:"
echo "  thimbleby                         start your workspace (made the first time) and open it"
echo "To update later, run this script again with the newer file."
