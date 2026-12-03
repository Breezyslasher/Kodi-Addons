"""The saved app list, and Flathub search. No Kodi imports, so it can be tested."""
import json
import os
import platform
import re
import urllib.request

FLATHUB_SEARCH = "https://flathub.org/api/v2/search"
UA = {"User-Agent": "plugin.program.applauncher", "Content-Type": "application/json"}


def machine_arch():
    m = platform.machine()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)


class AppList:
    """apps.json in the add-on's profile: [{"id", "name", "kind", "source", "icon"}]"""

    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                apps = json.load(f)
            return apps if isinstance(apps, list) else []
        except (OSError, ValueError):
            return []

    def save(self, apps):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(apps, f, indent=2)
        os.replace(tmp, self.path)

    def get(self, app_id):
        return next((a for a in self.load() if a["id"] == app_id), None)

    def add(self, name, kind, source, icon=""):
        apps = self.load()
        app = {"id": unique_id(name, [a["id"] for a in apps]), "name": name,
               "kind": kind, "source": source, "icon": icon}
        apps.append(app)
        self.save(apps)
        return app

    def remove(self, app_id):
        apps = self.load()
        gone = next((a for a in apps if a["id"] == app_id), None)
        self.save([a for a in apps if a["id"] != app_id])
        return gone

    def rename(self, app_id, name):
        apps = self.load()
        for a in apps:
            if a["id"] == app_id:
                a["name"] = name
        self.save(apps)


def unique_id(name, taken):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "app"
    candidate, n = base, 2
    while candidate in taken:
        candidate = "%s-%d" % (base, n)
        n += 1
    return candidate


def search_flathub(query, arch=None, timeout=15):
    """[{"app_id", "name", "summary", "icon"}] for apps that run on ``arch``."""
    arch = arch or machine_arch()
    body = json.dumps({"query": query}).encode()
    req = urllib.request.Request(FLATHUB_SEARCH, data=body, headers=UA, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        hits = json.load(resp).get("hits", [])
    out = []
    for h in hits:
        if h.get("arches") and arch not in h["arches"]:
            continue
        if not h.get("app_id"):
            continue
        out.append({"app_id": h["app_id"], "name": h.get("name") or h["app_id"],
                    "summary": h.get("summary") or "", "icon": h.get("icon") or ""})
    return out


def parse_github_repo(text):
    """'owner/repo' from 'owner/repo' or a github.com URL, else None."""
    text = text.strip()
    m = re.match(r"^(?:https?://)?(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/.*)?$", text)
    if not m:
        m = re.match(r"^([\w.-]+)/([\w.-]+)$", text)
    return "%s/%s" % m.groups() if m else None
