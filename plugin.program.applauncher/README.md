# App Launcher

Run desktop apps from Kodi on LibreELEC. Add any app from
[Flathub](https://flathub.org) or an AppImage, and it appears in the add-on as
an item you start with the remote. Kodi stops while the app runs and starts
again when you close it.

Some apps that work well this way: RetroArch, Moonlight, Spotify, Firefox or
Chromium, Jellyfin Media Player, Heroic, Lutris, Discord.

## Requirements

- LibreELEC 12 or newer on x86_64 (Intel or AMD graphics) or a Raspberry Pi 4/5
  (the Pi is untested; only apps Flathub builds for aarch64 are offered there)
- The **Docker** add-on from the LibreELEC repository (Add-ons > Install from
  repository > LibreELEC Add-ons > Services > Docker)
- A network connection the first time each app starts

## Using it

1. Open **Add-ons > Program add-ons > App Launcher**.
2. Choose **Add an app from Flathub...**, search, and pick the app. Or choose
   **Add an AppImage...** and give a GitHub project (`owner/repo`; the newest
   release with an AppImage for your machine is used), a download link, or a
   file on the device.
3. Select the app to start it. The very first start sets up the container and
   downloads the app, which takes a few minutes; later starts take seconds.
4. Close the app the usual way, or with the exit hotkey: **Ctrl + Alt +
   Backspace** on a keyboard, or hold **L1 + R1 + Select + Start** on a gamepad
   (both can be changed in the settings).

Use the context menu on an app to rename or remove it. Removing a Flathub app
uninstalls it the next time any app is started.

## Settings

- **Check for app updates on every start** – updates Flathub apps and GitHub
  AppImages before starting them. Offline, the installed version starts.
- **Stable GitHub releases only** – skip pre-releases for GitHub AppImages.
- **Exit hotkey** – keyboard and gamepad combinations that close the app.
- **Reset app container** – removes the Docker container if starting keeps
  failing. Installed apps, their logins and their settings are kept.

## How it works

Like the Steamlink add-on, App Launcher starts a script as a transient systemd
unit, which runs an Ubuntu 24.04 container with access to the GPU, input
devices and sound. Inside, the app runs full screen on
[cage](https://github.com/cage-kiosk/cage), a kiosk Wayland compositor (with
XWayland for X11 apps), and its sound goes through PulseAudio to the same ALSA
device Kodi uses. Kodi is stopped while the app has the screen.

Everything that should last is kept in
`addon_data/plugin.program.applauncher/data`: Flatpak apps and runtimes
(`flatpak/`), unpacked AppImages (`apps/`) and the apps' own settings and
logins (`home/`). Flatpak runtimes are large: expect 1-2 GB for the first app,
less for the next ones that share a runtime.

## Troubleshooting

The log of the last start is
`addon_data/plugin.program.applauncher/applauncher.log`.

- **"could not be started" on the first start** – check the network, then try
  again; the log shows which step failed.
- **An AppImage starts with missing libraries** – the log names them
  ("libraries the app needs that are missing"). AppImages expect some libraries from the system; the
  container has the common ones. A Flathub version of the app, if there is
  one, usually works better.
- **No sound** – the app plays on the device chosen in Kodi's audio settings
  (Settings > System > Audio > Audio output device).
- **Still stuck** – use **Reset app container** in the settings.
