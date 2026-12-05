# salix-update-notifier

salix-update-notifier is a daemon that provides system tray
notifications if package updates are available from on-line package
repositories. It uses slapt-get to determine if there are any updates
available and salix-update-manager to actually perform the package
updates.

## Requirements

salix-update-notifier can be used on any slackware or slackware based
system that uses slapt-get for package managemenet. It additionally
requires polkit to be present in the system, as that is what is used to
gain root privileges when system packages are updated.

## Performing updates

By clicking on the system tray notification, you will get a window
prompting for action. You can cancel the operation and leave updating
for a later time or you can press OK to perform the package updates.
Updating system packages of course requires root privileges, so
salix-update-manager is launched through `pkexec` and polkit will ask
you to authenticate as an administrator before it starts. The polkit
action that controls this is `org.salixos.salix-update-manager`,
installed in `/usr/share/polkit-1/actions`, and it can be adjusted there
if a different authorization policy is preferred.

Once you press OK the window gets out of the way and the update carries
on in the system tray. The tray icon turns round while the update runs
(set `tray-spin=false` in the configuration file to keep it still).
Hovering over it shows what is being updated and how far along it is,
and clicking it brings the window back. The icon stops turning and
changes when everything has finished, and clicking it then
closes the update manager and clears the icon away without bringing up
any further windows. If `notification=true` is set in the configuration
file, a notification is also shown when the update finishes.

Left to itself, the finished tray icon closes on its own after two
minutes, so that an icon nobody noticed does not keep the notifier from
checking for updates again. Set `exit-timeout` in the configuration file
to change how long it waits: the value is a number with an optional
`s`, `m`, `h` or `d` suffix, in the same style as `interval`. Setting it
to `never` (or to `0`) keeps the tray icon and window around until they
are dismissed by hand. The countdown only runs while the window is
hidden, and bringing the window back up cancels it. Should
anything go wrong, the update stops at the step that failed rather than
carrying on, the window comes back on its own to show the error instead
of leaving it hidden in the tray, and clicking the icon brings the
window up as usual rather than closing it. The final flatpak tidying-up
steps are the exception: by then the updates have already been applied,
so a failure there is reported but the run still finishes and counts as
a success.

If flatpak is installed, you will first be asked to choose between
updating the system installation and updating only your own user's
flatpak installation. Only the former goes through polkit; updating your
user's flatpaks needs no authentication at all, since no root privileges
are involved.

## Refreshing the package database

salix-update-notifier by default puts a script named `slapt-get-update`
in your system's `/etc/cron.hourly` directory, so the package database
can be refreshed every hour. If you don't like that, you can move the
scripts to `/etc/cron.daily`, so it is run once a day.

## Configuration

The salix-update-notifier daemon will check every 2 hours by default for
package updates. You can change that interval systemwide by editing the
`interval` line in file `/etc/salix-update-notifier.conf`.

Alternatively you can change the interval per user, by creating a
`$HOME/.config/salix-update-notifier` settings file with a line setting
an `interval` variable, similar to how it is in the
`/etc/salix-update-notifier.conf` file. Insert:

```
interval=30m
```

for example if you want it to run every 30 minutes. The number format is
a number followed by a suffix, which may be `s` for seconds (but you
really shouldn't use such a small interval), `m` for minutes, `h` for
hours or `d` for days. Any other lines in that file will be ignored.
