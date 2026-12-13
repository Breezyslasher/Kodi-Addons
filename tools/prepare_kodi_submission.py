#!/usr/bin/env python3
"""Make a clean copy of an add-on for a pull request to Kodi's official repo.

    tools/prepare_kodi_submission.py plugin.video.fawesome
    tools/prepare_kodi_submission.py plugin.video.fawesome --out ~/repo-plugins
    tools/prepare_kodi_submission.py script.module.lyricsview --branch omega --no-check

The copy holds only what Kodi's reviewers want to see:

- git-tracked files only, so a personal build's gitignored ``baked_*.py``
  credentials can never end up in a public pull request;
- none of the repository's development files: docs/, tools/, tests/,
  README and other Markdown, dot files, caches (the same rules as
  tools/build_addon_zip.py, plus Markdown);
- no executable bits.

In the copy (never in this repository) addon.xml is adjusted for the target
Kodi branch: from Nexus on, xbmc.python 3.0.0 becomes 3.0.1 (the checker
warns otherwise; this repository keeps 3.0.0 where an add-on still supports
Kodi 19), and the ``start`` attribute on xbmc.service is dropped (the Omega
schema rejects it; Kodi's default is the same as start="login").

Then it checks what kodi-addon-checker does not (LICENSE.txt, news length,
icon, fanart) and runs kodi-addon-checker on the copy if it is installed
(pip install kodi-addon-checker). Copy the folder into your clone of
xbmc/repo-plugins or xbmc/repo-scripts as the guide describes.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "tools"))
import build_addon_zip as rules  # noqa: E402

BRANCHES = ["matrix", "nexus", "omega", "piers"]
EXTRA_SKIP_NAMES = {"Dockerfile", "docker-compose.yml"}
NEWS_LIMIT = 1500


def repo_for(addon_xml_root):
    points = {e.get("point") for e in addon_xml_root.findall("extension")}
    return "xbmc/repo-plugins" if "xbmc.python.pluginsource" in points else "xbmc/repo-scripts"


def shipped_files(addon):
    """Tracked files of the add-on that belong in the submission."""
    out = subprocess.run(["git", "-C", HERE, "ls-files", "-z", "--", addon],
                         check=True, capture_output=True).stdout.decode()
    kept = []
    for rel in filter(None, out.split("\0")):
        parts = rel.split("/")
        name = parts[-1]
        if any(p in rules.SKIP_DIRS for p in parts[1:-1]):
            continue
        if (name in rules.SKIP_NAMES or name in EXTRA_SKIP_NAMES or name.startswith(".")
                or name.endswith(rules.SKIP_SUFFIXES) or name.lower().endswith(".md")
                or rules._is_baked(name)):
            continue
        kept.append(rel)
    return kept


def adjust_addon_xml(path, branch):
    text = open(path, encoding="utf-8").read()
    changes = []
    if BRANCHES.index(branch) >= BRANCHES.index("nexus"):
        new = re.sub(r'(<import\s+addon="xbmc\.python"\s+version=")3\.0\.0(")', r"\g<1>3.0.1\2", text)
        if new != text:
            changes.append("xbmc.python 3.0.0 -> 3.0.1")
            text = new
    new = re.sub(r'(<extension\s+point="xbmc\.service"[^>]*?)\s+start="[^"]*"', r"\1", text)
    if new != text:
        changes.append('removed start="..." from xbmc.service')
        text = new
    if changes:
        open(path, "w", encoding="utf-8", newline="\n").write(text)
    return changes


def own_checks(folder):
    problems = []
    root = ET.parse(os.path.join(folder, "addon.xml")).getroot()
    meta = root.find("./extension[@point='xbmc.addon.metadata']")
    if not os.path.isfile(os.path.join(folder, "LICENSE.txt")):
        problems.append("LICENSE.txt is missing")
    news = (meta.findtext("news") if meta is not None else "") or ""
    if len(news) >= NEWS_LIMIT:
        problems.append("<news> is %d characters (limit %d)" % (len(news), NEWS_LIMIT))
    if not news.strip().lstrip("v").startswith(root.get("version")):
        problems.append("<news> does not start with version %s" % root.get("version"))
    for tag in ("summary", "description"):
        if meta is None or not any(e.get("lang") == "en_GB" for e in meta.findall(tag)):
            problems.append('no <%s lang="en_GB">' % tag)
    for tag in ("license", "source"):
        if meta is None or not (meta.findtext(tag) or "").strip():
            problems.append("no <%s>" % tag)
    settings = os.path.join(folder, "resources", "settings.xml")
    if os.path.isfile(settings) and not open(settings, encoding="utf-8").read().lstrip().startswith("<?xml"):
        problems.append("resources/settings.xml has no XML declaration")
    try:
        from PIL import Image
    except ImportError:
        return problems + ["(Pillow not installed: icon and fanart not checked)"]
    assets = meta.find("assets") if meta is not None else None
    icon = assets.findtext("icon") if assets is not None else None
    if icon and os.path.isfile(os.path.join(folder, icon)):
        im = Image.open(os.path.join(folder, icon))
        if im.size not in ((256, 256), (512, 512)):
            problems.append("icon is %dx%d, not 256x256 or 512x512" % im.size)
        if "A" in im.getbands() and im.getchannel("A").getextrema()[0] < 255:
            problems.append("icon has transparency")
    fanart = assets.findtext("fanart") if assets is not None else None
    if fanart and os.path.isfile(os.path.join(folder, fanart)):
        im = Image.open(os.path.join(folder, fanart))
        if im.size not in ((1280, 720), (1920, 1080), (3840, 2160)) or im.format != "JPEG":
            problems.append("fanart is a %dx%d %s, not a 16:9 JPEG" % (im.size + (im.format,)))
    return problems


def main(argv):
    args = [a for a in argv[1:]]
    branch = "omega"
    out = os.path.join(tempfile.gettempdir(), "kodi-submission")
    if "--branch" in args:
        branch = args.pop(args.index("--branch") + 1)
        args.remove("--branch")
    if "--out" in args:
        out = os.path.expanduser(args.pop(args.index("--out") + 1))
        args.remove("--out")
    run_checker = "--no-check" not in args
    names = [a for a in args if not a.startswith("--")]
    if len(names) != 1 or branch not in BRANCHES:
        raise SystemExit(__doc__)
    addon = names[0].strip("/")
    if not os.path.isfile(os.path.join(HERE, addon, "addon.xml")):
        raise SystemExit("%s has no addon.xml" % addon)

    target = os.path.join(out, addon)
    if os.path.exists(target):
        shutil.rmtree(target)
    files = shipped_files(addon)
    for rel in files:
        dest = os.path.join(out, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(os.path.join(HERE, rel), dest)
        os.chmod(dest, 0o644)
    changes = adjust_addon_xml(os.path.join(target, "addon.xml"), branch)
    root = ET.parse(os.path.join(target, "addon.xml")).getroot()
    version = root.get("version")

    print("%s %s -> %s (%d files)" % (addon, version, target, len(files)))
    for c in changes:
        print("  adjusted for %s: %s" % (branch, c))
    problems = own_checks(target)
    for p in problems:
        print("  PROBLEM: " + p)

    status = 1 if any(not p.startswith("(") for p in problems) else 0
    if run_checker:
        if shutil.which("kodi-addon-checker"):
            res = subprocess.run(["kodi-addon-checker", "--branch=" + branch, addon],
                                 cwd=out, capture_output=True, text=True)
            lines = re.sub(r"\x1b\[[0-9;]*m", "", res.stdout + res.stderr).splitlines()
            shown = [l for l in lines if l.startswith(("ERROR", "WARN"))]
            print("  kodi-addon-checker:")
            for l in shown or ["no errors or warnings"]:
                print("    " + l)
            status = status or (1 if any(l.startswith("ERROR") for l in lines) else 0)
        else:
            print("  (kodi-addon-checker not installed: pip install kodi-addon-checker)")

    print("\nNext: copy %s into your clone of %s (branch %s), then\n"
          "  git add -A %s && git commit -m \"[%s] v%s\"\n"
          "One commit, only this folder; the PR title is the same as the commit."
          % (target, repo_for(root), branch, addon, addon, version))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv))
