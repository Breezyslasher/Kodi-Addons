#!/usr/bin/python3
"""Install or update the app to launch, and write the command that runs it.

Runs inside the container (see launch-container.sh), reading /data/launch.json,
which the add-on writes before each start:

    {"id": "spotify", "name": "Spotify", "kind": "flatpak",
     "source": "com.spotify.Client", "update": true, "stable_only": false}

kind / source:
  flatpak   a Flathub app id. Installed system-wide in the container; the
            installation lives in /data/flatpak so it survives a reset.
  appimage  "github:owner/repo"   newest release with an AppImage for this
                                  machine (pre-releases too unless stable_only)
            "https://..."         a direct download link
            "local"               /data/apps/<id>/source.AppImage, copied
                                  there by the add-on from a file you picked
            AppImages are unpacked (no FUSE in a container) to
            /data/apps/<id>/app and started through their AppRun.

The command is written NUL-separated to the file given as argument. Prints
###STATUS lines for Kodi's progress dialog. Exit status 0 when the app is
ready to run (an update that failed still starts the installed copy), else 1.
"""
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request

DATA = os.environ.get("APPLAUNCHER_DATA", "/data")
UA = {"User-Agent": "plugin.program.applauncher"}


def status(code, text):
    print("###STATUS(%d):%s" % (code, text), flush=True)


def machine_arch():
    m = platform.machine()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)


# --- Flatpak -------------------------------------------------------------------

def flatpak(*args, check=True):
    return subprocess.run(["flatpak"] + list(args), check=check)


def prepare_flatpak(app):
    app_id = app["source"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", app_id or ""):
        raise ValueError("not a Flatpak app id: %r" % app_id)
    flatpak("remote-add", "--system", "--if-not-exists", "flathub",
            "https://dl.flathub.org/repo/flathub.flatpakrepo")
    installed = flatpak("info", "--system", app_id, check=False).returncode == 0
    if not installed:
        status(108, "Downloading %s from Flathub (first start takes a few minutes)" % app["name"])
        flatpak("install", "--system", "--noninteractive", "-y", "flathub", app_id)
    elif app.get("update", True):
        status(107, "Checking for %s updates" % app["name"])
        if flatpak("update", "--system", "--noninteractive", "-y", app_id, check=False).returncode:
            print("Update failed, starting the installed version", flush=True)
    return ["flatpak", "run", "--system", app_id]


# --- AppImage ------------------------------------------------------------------

ARCH_TOKENS = {"x86_64": ("x86_64", "x86-64", "amd64", "x64"),
               "aarch64": ("aarch64", "arm64")}


def asset_matches(name, arch):
    low = name.lower()
    if not low.endswith(".appimage"):
        return False
    tokens = ARCH_TOKENS.get(arch, (arch,))
    others = [t for a, ts in ARCH_TOKENS.items() if a != arch for t in ts]
    if any(t in low for t in tokens):
        return True
    # No architecture in the name: most projects only build x86_64 then.
    return arch == "x86_64" and not any(t in low for t in others)


def pick_release(releases, arch, stable_only):
    """(tag, asset name, url) of the newest release with a matching AppImage."""
    for rel in releases:  # newest first
        if rel.get("draft") or (stable_only and rel.get("prerelease")):
            continue
        for asset in rel.get("assets", []):
            if asset_matches(asset["name"], arch):
                return rel["tag_name"], asset["name"], asset["browser_download_url"]
    return None


def http_get(url, dest=None, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if dest is None:
            return resp.read(), resp.headers
        total = int(resp.headers.get("Content-Length") or 0)
        done, last = 0, -1
        with open(dest, "wb") as out:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total and done * 10 // total != last:
                    last = done * 10 // total
                    print("Downloading update %d%% (%d MB)" % (done * 100 // total, done >> 20), flush=True)
        if total and done != total:
            raise IOError("download incomplete: %d of %d bytes" % (done, total))
        return None, resp.headers


def unpack(appimage, app_dir, source):
    status(109, "Unpacking")
    work = app_dir + ".new"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    os.chmod(appimage, 0o755)
    subprocess.run([appimage, "--appimage-extract"], cwd=work, check=True,
                   stdout=subprocess.DEVNULL)
    root = os.path.join(work, "squashfs-root")
    if not os.access(os.path.join(root, "AppRun"), os.X_OK):
        raise RuntimeError("no AppRun inside %s" % os.path.basename(appimage))
    with open(os.path.join(root, ".installed-from"), "w", encoding="utf-8") as f:
        f.write(source + "\n")
    shutil.rmtree(app_dir, ignore_errors=True)
    os.rename(root, app_dir)
    shutil.rmtree(work, ignore_errors=True)
    print("Installed %s" % source, flush=True)


def installed_from(app_dir):
    try:
        with open(os.path.join(app_dir, ".installed-from"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def prepare_appimage(app):
    base = os.path.join(DATA, "apps", app["id"])
    app_dir = os.path.join(base, "app")
    os.makedirs(base, exist_ok=True)
    have = os.access(os.path.join(app_dir, "AppRun"), os.X_OK)
    source = app["source"]

    try:
        if source == "local":
            path = os.path.join(base, "source.AppImage")
            marker = "local:%d:%d" % (os.path.getsize(path), int(os.path.getmtime(path)))
            if marker != installed_from(app_dir) or not have:
                unpack(path, app_dir, marker)
        elif have and not app.get("update", True):
            print("Update check off, using %s" % installed_from(app_dir), flush=True)
        elif source.startswith("github:"):
            repo = source[len("github:"):]
            status(107, "Checking for %s updates" % app["name"])
            body, _ = http_get("https://api.github.com/repos/%s/releases?per_page=20" % repo, timeout=20)
            found = pick_release(json.loads(body), machine_arch(), app.get("stable_only"))
            if not found:
                raise RuntimeError("no %s AppImage in %s's recent releases" % (machine_arch(), repo))
            tag, name, url = found
            marker = "%s/%s" % (tag, name)
            if marker == installed_from(app_dir) and have:
                print("%s %s is up to date" % (app["name"], tag), flush=True)
            else:
                status(108, "Downloading %s %s" % (app["name"], tag))
                tmp = os.path.join(base, "download.AppImage")
                http_get(url, tmp)
                unpack(tmp, app_dir, marker)
                os.remove(tmp)
        elif source.startswith(("http://", "https://")):
            status(107, "Checking for %s updates" % app["name"])
            req = urllib.request.Request(source, headers=UA, method="HEAD")
            with urllib.request.urlopen(req, timeout=20) as resp:
                h = resp.headers
            marker = "%s|%s|%s" % (source, h.get("ETag", ""), h.get("Last-Modified") or h.get("Content-Length", ""))
            if marker == installed_from(app_dir) and have:
                print("%s is up to date" % app["name"], flush=True)
            else:
                status(108, "Downloading %s" % app["name"])
                tmp = os.path.join(base, "download.AppImage")
                http_get(source, tmp)
                unpack(tmp, app_dir, marker)
                os.remove(tmp)
        else:
            raise ValueError("unknown AppImage source %r" % source)
    except Exception as e:
        print("Update check failed: %s" % e, flush=True)
        if not os.access(os.path.join(app_dir, "AppRun"), os.X_OK):
            raise
        print("Starting the installed %s" % app["name"], flush=True)

    return ["env", "APPDIR=%s" % app_dir, os.path.join(app_dir, "AppRun")]


def remove_pending():
    """Uninstall Flatpak apps the add-on removed from its list."""
    path = os.path.join(DATA, "uninstall.txt")
    try:
        with open(path, encoding="utf-8") as f:
            app_ids = [l.strip() for l in f if re.fullmatch(r"[A-Za-z0-9_.-]+", l.strip())]
    except OSError:
        return
    for app_id in app_ids:
        if flatpak("info", "--system", app_id, check=False).returncode == 0:
            status(106, "Removing %s" % app_id)
            flatpak("uninstall", "--system", "--noninteractive", "-y", app_id, check=False)
    if app_ids:
        flatpak("uninstall", "--system", "--noninteractive", "-y", "--unused", check=False)
    os.remove(path)


def main():
    out = sys.argv[1]
    try:
        remove_pending()
    except Exception as e:  # never block a launch over cleanup
        print("Removing old apps failed: %s" % e, flush=True)
    with open(os.path.join(DATA, "launch.json"), encoding="utf-8") as f:
        app = json.load(f)
    try:
        if app["kind"] == "flatpak":
            cmd = prepare_flatpak(app)
        elif app["kind"] == "appimage":
            cmd = prepare_appimage(app)
        else:
            raise ValueError("unknown kind %r" % app["kind"])
    except Exception as e:
        print("%s could not be installed: %s" % (app.get("name", "The app"), e), flush=True)
        return 1
    with open(out, "w", encoding="utf-8") as f:
        f.write("\0".join(cmd) + "\0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
