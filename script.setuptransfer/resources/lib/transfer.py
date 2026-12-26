"""Back up a whole Kodi setup to one zip, and restore it on another device.

No Kodi imports, so it can be tested on its own. The zip holds:

    manifest.json          what is inside and where it came from
    addons/...             special://home/addons (minus packages/ and temp/)
    userdata/...           special://masterprofile: settings, sources, skin
                           settings, add-on data (logins), databases, ...

Add-ons with native code (.so/.dll/...) or a <platform> other than "all" only
run on the kind of device they were installed on. When the backup comes from
another kind of device they are left out of the restore and installed again
from their repository on the next start (see service.py).
"""
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET

FORMAT = 1
MANIFEST = "manifest.json"

# Never backed up (relative to the addons/ or userdata/ root)
SKIP_ADDONS = ("packages", "temp")
SKIP_SUFFIXES = (".restore-tmp", ".part", ".pyc", ".pyo")
THUMBNAIL_PATHS = ("Thumbnails",)
TEXTURES_DB = re.compile(r"^Database/Textures\d+\.db$")
NATIVE = re.compile(r"\.(so(\.\d+)*|dll|dylib|pyd|exe)$", re.I)
# Files never checked for being programs
PLAIN = (".py", ".xml", ".po", ".txt", ".md", ".json", ".png", ".jpg", ".jpeg", ".gif",
         ".webp", ".ttf", ".otf", ".xbt", ".html", ".css", ".js", ".pem", ".crt", ".svg")
EXECUTABLE_MAGIC = (b"\x7fELF", b"MZ", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")
DB_NAME = re.compile(r"^(?P<name>[A-Za-z]+?)(?P<version>\d+)\.db$")
# Already compressed: stored as they are
STORED = (".zip", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp3", ".mp4", ".mkv", ".gz", ".xz")

# Settings that belong to the device, not the setup (kept on restore when
# "keep this device's audio and display settings" is on)
DEVICE_SETTINGS = (
    "audiooutput.audiodevice", "audiooutput.passthroughdevice", "audiooutput.channels",
    "audiooutput.passthrough", "audiooutput.ac3passthrough", "audiooutput.eac3passthrough",
    "audiooutput.dtspassthrough", "audiooutput.truehdpassthrough", "audiooutput.dtshdpassthrough",
    "videoscreen.monitor", "videoscreen.screen", "videoscreen.resolution", "videoscreen.screenmode",
    "videoscreen.whitelist", "videoscreen.limitgui", "videoscreen.blankdisplays",
    "videoplayer.adjustrefreshrate", "videoplayer.usedisplayasclock",
    "videoplayer.useprimedecoder", "videoplayer.usemediacodec", "videoplayer.usemediacodecsurface",
    "videoplayer.usedxva2", "videoplayer.usevaapi", "videoplayer.usevdpau",
    "coreelec.amlogic.limit4k8bit",
    "services.devicename",
)


class TransferError(Exception):
    pass


class Cancelled(Exception):
    pass


# --- Add-on facts --------------------------------------------------------------

def addon_info(addon_dir):
    """{"id", "version", "name", "platform_specific"} or None if not an add-on."""
    try:
        root = ET.parse(os.path.join(addon_dir, "addon.xml")).getroot()
    except (OSError, ET.ParseError):
        return None
    if root.tag != "addon" or not root.get("id"):
        return None
    platform = root.findtext(".//extension[@point='xbmc.addon.metadata']/platform") or "all"
    native = platform.strip() not in ("all", "")
    if not native:
        native = _has_program(addon_dir)
    return {"id": root.get("id"), "version": root.get("version", ""),
            "name": root.get("name", root.get("id")), "platform_specific": native}


def _has_program(addon_dir):
    """Native libraries, or programs (ELF, Windows, macOS) without an extension."""
    for dirpath, _dirs, files in os.walk(addon_dir):
        for f in files:
            if NATIVE.search(f):
                return True
            if f.lower().endswith(PLAIN):
                continue
            try:
                with open(os.path.join(dirpath, f), "rb") as fh:
                    head = fh.read(4)
            except OSError:
                continue
            if head.startswith(EXECUTABLE_MAGIC):
                return True
    return False


def list_addons(addons_root):
    out = []
    try:
        names = sorted(os.listdir(addons_root))
    except OSError:
        return out
    for name in names:
        if name in SKIP_ADDONS:
            continue
        info = addon_info(os.path.join(addons_root, name))
        if info:
            info["folder"] = name
            out.append(info)
    return out


# --- Backup --------------------------------------------------------------------

def _inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def collect(roots, include_thumbnails=False, exclude=()):
    """[(zip name, file path, size)] for {"addons": path, "userdata": path}."""
    files = []
    for prefix, root in roots.items():
        for dirpath, dirs, names in os.walk(root):
            rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
            rel_dir = "" if rel_dir == "." else rel_dir
            keep = []
            for d in sorted(dirs):
                rel = (rel_dir + "/" + d).lstrip("/")
                full = os.path.join(dirpath, d)
                if prefix == "addons" and rel in SKIP_ADDONS:
                    continue
                if prefix == "userdata" and not include_thumbnails and rel in THUMBNAIL_PATHS:
                    continue
                if any(_inside(full, e) for e in exclude):
                    continue
                if os.path.islink(full):
                    continue
                keep.append(d)
            dirs[:] = keep
            for n in sorted(names):
                rel = (rel_dir + "/" + n).lstrip("/")
                full = os.path.join(dirpath, n)
                if n.endswith(SKIP_SUFFIXES) or os.path.islink(full) or not os.path.isfile(full):
                    continue
                if prefix == "userdata" and not include_thumbnails and TEXTURES_DB.match(rel):
                    continue
                if any(_inside(full, e) for e in exclude):
                    continue
                files.append(("%s/%s" % (prefix, rel), full, os.path.getsize(full)))
    return files


def _snapshot_db(path, tmpdir):
    """A consistent copy of an SQLite database Kodi may have open."""
    dest = os.path.join(tmpdir, "snapshot.db")
    if os.path.exists(dest):
        os.remove(dest)
    try:
        src = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
        try:
            out = sqlite3.connect(dest)
            with out:
                src.backup(out)
            out.close()
        finally:
            src.close()
        return dest
    except sqlite3.Error:
        return path  # not SQLite after all, or locked: copy the file as it is


def backup(roots, dest_zip, manifest, include_thumbnails=False, exclude=(), progress=None,
           temp_dir=None):
    """Write the zip. progress(done_bytes, total_bytes, name) may raise Cancelled.

    Writes dest_zip + ".part" and renames it when complete.
    """
    files = collect(roots, include_thumbnails, exclude)
    total = sum(f[2] for f in files) or 1
    manifest = dict(manifest, format=FORMAT, files=len(files), bytes=total,
                    include_thumbnails=include_thumbnails,
                    addons=[{k: a[k] for k in ("id", "version", "name", "platform_specific", "folder")}
                            for a in list_addons(roots["addons"])])
    part = dest_zip + ".part"
    done = 0
    tmpdir = tempfile.mkdtemp(prefix="setuptransfer-", dir=temp_dir)
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            zf.writestr(MANIFEST, json.dumps(manifest, indent=2))
            for name, path, size in files:
                if progress:
                    progress(done, total, name)
                src = path
                if name.startswith("userdata/Database/") and name.endswith(".db"):
                    src = _snapshot_db(path, tmpdir)
                kind = zipfile.ZIP_STORED if name.lower().endswith(STORED) else zipfile.ZIP_DEFLATED
                try:
                    zf.write(src, name, compress_type=kind)
                except (OSError, ValueError):
                    pass  # vanished or unreadable while backing up: skip it
                done += size
        os.replace(part, dest_zip)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if progress:
        progress(total, total, "")
    return manifest


# --- Restore -------------------------------------------------------------------

def read_manifest(zip_path):
    try:
        with zipfile.ZipFile(zip_path) as zf:
            manifest = json.loads(zf.read(MANIFEST))
    except (KeyError, ValueError, zipfile.BadZipFile, OSError):
        raise TransferError("not a Setup Transfer backup")
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise TransferError("made by a newer version of Setup Transfer")
    return manifest


def plan_restore(manifest, this_platform, self_id):
    """(addon folders to leave out, addon ids to install again afterwards)."""
    skip, reinstall = {self_id}, []
    other_device = manifest.get("platform") != this_platform
    for a in manifest.get("addons", []):
        if a["id"] == self_id:
            skip.add(a.get("folder", a["id"]))
        elif other_device and a.get("platform_specific"):
            skip.add(a.get("folder", a["id"]))
            reinstall.append(a["id"])
    return skip, reinstall


def _safe_target(roots, name):
    prefix, _, rel = name.partition("/")
    root = roots.get(prefix)
    if root is None or not rel or rel.endswith("/"):
        return None
    parts = rel.split("/")
    if rel.startswith("/") or "\\" in rel or any(p in ("", ".", "..") for p in parts) or ":" in parts[0]:
        raise TransferError("unsafe path in the backup: %s" % name)
    return prefix, rel, os.path.join(root, *parts)


def _older_dbs_win(db_dir, restored):
    """Remove this device's newer-version databases that a restored older one
    replaces, so Kodi upgrades the restored one instead of ignoring it."""
    removed = []
    try:
        present = os.listdir(db_dir)
    except OSError:
        return removed
    for name in restored:
        m = DB_NAME.match(name)
        if not m:
            continue
        for other in present:
            o = DB_NAME.match(other)
            if o and o.group("name") == m.group("name") and int(o.group("version")) > int(m.group("version")):
                try:
                    os.remove(os.path.join(db_dir, other))
                    removed.append(other)
                except OSError:
                    pass
    return removed


def addon_depths(zip_path):
    """{add-on folder: the most names a path in it has, its folder's with them}"""
    depth = {}
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            parts = name.rstrip("/").split("/")
            if parts[0] == "addons" and len(parts) > 2:
                depth[parts[1]] = max(depth.get(parts[1], 0), len(parts) - 1)
    return depth


def restore(zip_path, roots, skip_addon_folders=(), progress=None, deep_addons=None):
    """Extract over roots. Returns (files written, [paths that failed]).

    deep_addons: {add-on folder: other addons root} for add-ons that go
    somewhere else (the PS Vita's ux0:kodi-addons/ for deep ones).
    """
    failed, written, restored_dbs = [], 0, []
    skip_addon_folders = set(skip_addon_folders)
    deep_addons = deep_addons or {}
    with zipfile.ZipFile(zip_path) as zf:
        members = [m for m in zf.infolist() if m.filename != MANIFEST and not m.is_dir()]
        targets = []
        for m in members:  # check every path before writing anything
            t = _safe_target(roots, m.filename)
            if t is None:
                continue
            prefix, rel, path = t
            if prefix == "addons":
                folder = rel.split("/")[0]
                if folder in skip_addon_folders:
                    continue
                if folder in deep_addons:
                    path = os.path.join(deep_addons[folder], *rel.split("/"))
            targets.append((m, prefix, rel, path))
        total = sum(m.file_size for m, _p, _r, _t in targets) or 1
        done = 0
        for m, prefix, rel, path in targets:
            if progress:
                progress(done, total, m.filename)
            tmp = path + ".restore-tmp"
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with zf.open(m) as src, open(tmp, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                try:
                    os.replace(tmp, path)
                except OSError:
                    if not os.path.exists(path):
                        raise
                    os.remove(path)  # file systems that can't rename over a file
                    os.rename(tmp, path)
                written += 1
                try:
                    ts = time.mktime(m.date_time + (0, 0, -1))
                    os.utime(path, (ts, ts))
                except (OSError, OverflowError, ValueError):
                    pass
                if prefix == "userdata" and rel.startswith("Database/") and rel.count("/") == 1:
                    restored_dbs.append(rel.split("/")[1])
            except (OSError, zipfile.BadZipFile) as e:
                failed.append("%s (%s)" % (m.filename, e))
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            done += m.file_size
    _older_dbs_win(os.path.join(roots["userdata"], "Database"), restored_dbs)
    if progress:
        progress(total, total, "")
    return written, failed


def device_settings(guisettings_path, ids=DEVICE_SETTINGS):
    """{id: element or None} of this device's own settings, read before a
    restore (None: the setting is at its default here)."""
    try:
        root = ET.parse(guisettings_path).getroot()
    except (OSError, ET.ParseError):
        return {}
    by_id = {s.get("id"): s for s in root.iter("setting")}
    return {sid: by_id.get(sid) for sid in ids}


def keep_settings(guisettings_path, kept):
    """Put device_settings() back into a restored guisettings.xml."""
    if not kept:
        return
    try:
        tree = ET.parse(guisettings_path)
    except (OSError, ET.ParseError):
        return
    root = tree.getroot()
    for sid, el in kept.items():
        for parent in root.iter():
            for child in list(parent):
                if child.tag == "setting" and child.get("id") == sid:
                    parent.remove(child)
        if el is not None:
            root.append(el)
    tmp = guisettings_path + ".restore-tmp"
    tree.write(tmp, encoding="utf-8", xml_declaration=False)
    try:
        os.replace(tmp, guisettings_path)
    except OSError:
        os.remove(guisettings_path)
        os.rename(tmp, guisettings_path)


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (n, unit)
        n /= 1024.0
