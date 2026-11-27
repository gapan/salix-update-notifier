Saved command output used by the tests.

- `slapt-get-upgrade.txt`: real `LANG=C.utf8 slapt-get --upgrade --simulate`
  output.
- `slapt-get-upgrade-new-deps.txt`: written by hand in the same format, to
  cover new dependencies and package names that contain hyphens.
- `flatpak-update.txt`: a trimmed real `LANG=C.utf8 flatpak update --system`
  transcript. Lines ending in `]: ` are prompts; `../fake-flatpak` waits for
  an answer at each one.
- `flatpak-update-eol-rebase.txt`, `flatpak-update-choose-remote.txt`:
  written by hand from the flatpak 1.18.4 source (`app/flatpak-cli-transaction.c`
  and `app/flatpak-tty-utils.c`), for its "Replace?" question about an
  end-of-life app and its question about which remote to install a runtime
  from.
- `flatpak-update-unknown-prompt.txt`: a made-up question, standing for one
  the app has no answer for.
- `flatpak-list.txt`, `flatpak-remote-ls.txt`: real output of
  `flatpak list --system --all --columns=application,branch,version` and
  `flatpak remote-ls --system --all --columns=application,name,version,branch`,
  cut down to the refs that appear in `flatpak-update.txt`.
