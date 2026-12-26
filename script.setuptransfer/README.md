# Setup Transfer

Move your whole Kodi setup to another device in one zip file. Install Setup
Transfer on the new device, restore the zip, and Kodi starts again set up
exactly like the old one, signed in to your add-ons.

## What is in the backup

Everything under Kodi's `addons` and `userdata` folders:

- installed add-ons, repositories and skins
- add-on settings and logins (`addon_data`)
- the skin and its settings, home menu and widgets (skin shortcuts too)
- Kodi's settings, sources, favourites, keymaps, playlists, passwords for
  network shares, profiles
- the video and music library with watched status and resume points, TV
  guide data

These are left out: downloaded add-on zips (`addons/packages`), temporary
files, and cached artwork. Kodi downloads the artwork again, and you can turn
on **Include thumbnails** if you want it in the backup anyway.

**The backup holds your logins and passwords. Keep it private.**

## Moving to a new device

1. On the old device, open **Add-ons > Program add-ons > Setup Transfer >
   Back up this setup** and choose where to save it: a USB stick, a folder,
   or a network share. The file is called
   `kodi-setup-<device>-<date>.zip`.
2. On the new device, install Setup Transfer, from the Breezyslasher
   repository or with **Install from zip file**.
3. Open it, choose **Restore a backup**, and pick the zip.
4. Kodi closes when the restore is done. Start it again. LibreELEC and
   CoreELEC start it by themselves.

## Different kinds of devices

You can restore a backup from a Windows PC onto a LibreELEC box, from a Fire
TV onto a Shield, and so on. Some add-ons contain code built for one kind of
device, such as InputStream add-ons or Python modules with compiled parts.
Setup Transfer leaves those out of the restore and installs them again from
their repositories when Kodi next starts. Their settings come across as
usual.

**Keep this device's audio and display settings** is on by default, so the
audio output, resolution, refresh rate, hardware decoding and device name stay
as the new device had them. Everything else comes from the backup.

"Kind of device" means the operating system, the processor, the Python version
in Kodi and, on Linux, the distribution. So LibreELEC and a desktop Linux on
the same PC count as different kinds too.

### From LibreELEC

- **InputStream Adaptive and PVR clients** are built into LibreELEC, not
  installed in Kodi's add-ons folder, so they aren't in the backup. Their
  settings are. On Android they come with Kodi. On a desktop Linux, install
  them with the distribution's packages, for example
  `sudo apt install kodi-inputstream-adaptive kodi-pvr-iptvsimple`, because
  Kodi's repository has no Linux builds of them.
- **Sources on LibreELEC's own disks or USB drives** (`/storage/...`,
  `/var/media/...`) don't exist on the other devices. Sources on network
  shares (`smb://`, `nfs://`) work everywhere, and so does a library built
  from them. For local paths, add a `<pathsubstitution>` to
  `advancedsettings.xml` on the new device, or re-add the source.
- **Getting the zip onto an Android device**: a USB stick or a network share.
  To install Setup Transfer itself from a zip, turn on **Settings > System >
  Add-ons > Unknown sources** first.

### To a PS Vita

Setup Transfer works with the [Kodi for PS Vita](https://github.com/SilverCrow2323/kodi-vita)
port (Kodi 21, Python 3.11):

- Copy the zip to the memory card with VitaShell (USB or FTP); the Vita port
  has no SMB or NFS. Then install Setup Transfer from its zip and restore.
- The Vita can't read files over 2 GB. Leave **Include thumbnails** off on the
  old device. If the backup is still too big, remove add-ons you won't use on
  the Vita before making it.
- A path on the Vita has at most 10 folder names. Add-ons that are too deep
  for the usual place, such as YouTube, go in `ux0:kodi-addons/`, as the port
  does when it installs them. The restore names any that are too deep even
  there and leaves them out.
- The Vita keeps its own skin, since the old device's may be too heavy for it.
  The restored skins are installed, and their settings came along: switch in
  **Settings > Interface > Skin**.
- InputStream Adaptive, IPTV Simple and PyCryptodome are built into the Vita
  port, so their LibreELEC copies are not needed. Their settings come along.
- The SPDW Tweaks (`ux0:data/kodi-spdw/tweaks.ini`) are not touched.

Restoring a backup from a newer Kodi onto an older Kodi asks first, because
add-ons and databases from a newer Kodi may not work on an older one. Going
from an older Kodi to a newer one is fine: Kodi upgrades the library when it
starts.

## Things to know

- Restoring replaces this device's add-ons and settings with the ones in the
  backup. Add-ons that are only on this device stay installed.
- Kodi has to close straight after a restore, without saving its settings.
  Otherwise it would write the settings it still has in memory over the
  restored ones. That's why it closes instead of exiting normally.
- Files outside Kodi's folders are not included, for example media on the
  device, or paths in your sources that only exist on the old device.
- Add-ons that tie a login to the device (some streaming services) may still
  ask you to sign in again.
- Windows: if a file is in use and can't be replaced, the restore says which
  one. Restore again, right after starting Kodi.
