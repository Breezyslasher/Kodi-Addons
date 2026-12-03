"""Tests for the app list and the AppImage install logic (no Kodi needed).

    python3 -m unittest discover -s tests
"""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "resources", "lib"))
import apps  # noqa: E402


def load_prepare(data_dir):
    os.environ["APPLAUNCHER_DATA"] = data_dir
    spec = importlib.util.spec_from_file_location(
        "prepare_app", os.path.join(ROOT, "resources", "bin", "bin", "prepare-app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AppListTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.list = apps.AppList(os.path.join(self.tmp.name, "sub", "apps.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_and_corrupt(self):
        self.assertEqual(self.list.load(), [])
        os.makedirs(os.path.dirname(self.list.path))
        with open(self.list.path, "w") as f:
            f.write("{not json")
        self.assertEqual(self.list.load(), [])

    def test_add_get_rename_remove(self):
        a = self.list.add("Retro Arch!", "flatpak", "org.libretro.RetroArch", "http://i/x.png")
        b = self.list.add("Retro Arch", "appimage", "github:a/b")
        self.assertEqual(a["id"], "retro-arch")
        self.assertEqual(b["id"], "retro-arch-2")
        self.list.rename("retro-arch", "RetroArch")
        self.assertEqual(self.list.get("retro-arch")["name"], "RetroArch")
        self.assertEqual(self.list.remove("retro-arch")["source"], "org.libretro.RetroArch")
        self.assertEqual([x["id"] for x in self.list.load()], ["retro-arch-2"])
        self.assertIsNone(self.list.get("nope"))

    def test_unique_id(self):
        self.assertEqual(apps.unique_id("!!!", []), "app")
        self.assertEqual(apps.unique_id("A", ["a", "a-2"]), "a-3")

    def test_parse_github_repo(self):
        for text in ("owner/repo", " https://github.com/owner/repo ",
                     "github.com/owner/repo.git", "https://github.com/owner/repo/releases/latest"):
            self.assertEqual(apps.parse_github_repo(text), "owner/repo", text)
        for text in ("", "repo", "https://gitlab.com/owner/repo", "a/b/c"):
            self.assertIsNone(apps.parse_github_repo(text), text)

    def test_search_flathub_filters_arch(self):
        hits = {"hits": [
            {"app_id": "a.X", "name": "X", "summary": "s", "icon": "i", "arches": ["x86_64", "aarch64"]},
            {"app_id": "a.Y", "name": "Y", "arches": ["x86_64"]},
            {"app_id": "a.Z", "name": "Z"},
            {"name": "no id"},
        ]}
        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        resp.read.return_value = json.dumps(hits).encode()
        with mock.patch("urllib.request.urlopen", return_value=resp) as urlopen:
            out = apps.search_flathub("x", arch="aarch64")
        self.assertEqual([h["app_id"] for h in out], ["a.X", "a.Z"])
        self.assertEqual(out[1]["summary"], "")
        req = urlopen.call_args[0][0]
        self.assertEqual(json.loads(req.data), {"query": "x"})


class ReleasePickTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.p = load_prepare(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_asset_matches(self):
        m = self.p.asset_matches
        self.assertTrue(m("App-1.0-x86_64.AppImage", "x86_64"))
        self.assertTrue(m("app_amd64.appimage", "x86_64"))
        self.assertTrue(m("App.AppImage", "x86_64"))          # no arch: x86_64
        self.assertFalse(m("App.AppImage", "aarch64"))
        self.assertFalse(m("App-arm64.AppImage", "x86_64"))
        self.assertTrue(m("App-arm64.AppImage", "aarch64"))
        self.assertFalse(m("App-x86_64.AppImage.zsync", "x86_64"))
        self.assertFalse(m("App-x86_64.tar.gz", "x86_64"))

    def test_pick_release(self):
        def asset(name):
            return {"name": name, "browser_download_url": "https://dl/" + name}
        releases = [
            {"tag_name": "v3", "draft": True, "assets": [asset("a-x86_64.AppImage")]},
            {"tag_name": "v2", "prerelease": True, "assets": [asset("a-x86_64.AppImage")]},
            {"tag_name": "v1.5", "assets": [asset("a.tar.gz")]},
            {"tag_name": "v1", "assets": [asset("a-arm64.AppImage"), asset("a-x86_64.AppImage")]},
        ]
        pick = self.p.pick_release
        self.assertEqual(pick(releases, "x86_64", False)[0], "v2")
        self.assertEqual(pick(releases, "x86_64", True),
                         ("v1", "a-x86_64.AppImage", "https://dl/a-x86_64.AppImage"))
        self.assertEqual(pick(releases, "aarch64", False)[1], "a-arm64.AppImage")
        self.assertIsNone(pick(releases, "riscv64", False))


FAKE_APPIMAGE = """#!/bin/sh
# Stands in for an AppImage: --appimage-extract makes squashfs-root/AppRun
[ "$1" = --appimage-extract ] || exit 2
mkdir -p squashfs-root
printf '#!/bin/sh\\necho %s\\n' > squashfs-root/AppRun
chmod +x squashfs-root/AppRun
"""


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = self.tmp.name
        self.p = load_prepare(self.data)

    def tearDown(self):
        self.tmp.cleanup()

    def write_fake(self, path, word):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(FAKE_APPIMAGE % word)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def run_cmd(self, cmd):
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()

    def test_local_appimage_unpacks_and_updates(self):
        app = {"id": "demo", "name": "Demo", "kind": "appimage", "source": "local", "update": True}
        src = os.path.join(self.data, "apps", "demo", "source.AppImage")
        self.write_fake(src, "one")
        cmd = self.p.prepare_appimage(app)
        self.assertEqual(self.run_cmd(cmd), "one")
        self.assertEqual(cmd[1], "APPDIR=" + os.path.join(self.data, "apps", "demo", "app"))

        # A new file (other size) is unpacked again
        self.write_fake(src, "two!")
        self.assertEqual(self.run_cmd(self.p.prepare_appimage(app)), "two!")

    def test_github_up_to_date_skips_download(self):
        app = {"id": "gh", "name": "GH", "kind": "appimage", "source": "github:o/r", "update": True}
        app_dir = os.path.join(self.data, "apps", "gh", "app")
        os.makedirs(app_dir)
        with open(os.path.join(app_dir, "AppRun"), "w") as f:
            f.write("#!/bin/sh\necho installed\n")
        os.chmod(os.path.join(app_dir, "AppRun"), 0o755)
        with open(os.path.join(app_dir, ".installed-from"), "w") as f:
            f.write("v1/a-x86_64.AppImage\n")
        releases = [{"tag_name": "v1", "assets": [
            {"name": "a-x86_64.AppImage", "browser_download_url": "https://dl/a"}]}]
        calls = []

        def fake_get(url, dest=None, timeout=60):
            calls.append(url)
            return json.dumps(releases).encode(), {}
        with mock.patch.object(self.p, "http_get", fake_get), \
                mock.patch.object(self.p, "machine_arch", return_value="x86_64"):
            cmd = self.p.prepare_appimage(app)
        self.assertEqual(calls, ["https://api.github.com/repos/o/r/releases?per_page=20"])
        self.assertEqual(self.run_cmd(cmd), "installed")

    def test_offline_falls_back_to_installed(self):
        app = {"id": "gh", "name": "GH", "kind": "appimage", "source": "github:o/r", "update": True}
        app_dir = os.path.join(self.data, "apps", "gh", "app")
        os.makedirs(app_dir)
        with open(os.path.join(app_dir, "AppRun"), "w") as f:
            f.write("#!/bin/sh\necho installed\n")
        os.chmod(os.path.join(app_dir, "AppRun"), 0o755)
        with mock.patch.object(self.p, "http_get", side_effect=OSError("offline")):
            self.assertEqual(self.run_cmd(self.p.prepare_appimage(app)), "installed")

    def test_offline_without_install_fails(self):
        app = {"id": "gh", "name": "GH", "kind": "appimage", "source": "github:o/r"}
        with mock.patch.object(self.p, "http_get", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                self.p.prepare_appimage(app)

    def test_bad_flatpak_id_rejected(self):
        with self.assertRaises(ValueError):
            self.p.prepare_flatpak({"source": "org.x; rm -rf /", "name": "x"})

    def test_main_writes_nul_separated_command(self):
        src = os.path.join(self.data, "apps", "demo", "source.AppImage")
        self.write_fake(src, "hi")
        with open(os.path.join(self.data, "launch.json"), "w") as f:
            json.dump({"id": "demo", "name": "Demo", "kind": "appimage", "source": "local"}, f)
        out = os.path.join(self.data, "cmd")
        with mock.patch.object(sys, "argv", ["prepare-app.py", out]):
            self.assertEqual(self.p.main(), 0)
        with open(out) as f:
            parts = f.read().split("\0")
        self.assertEqual(parts[-1], "")
        self.assertTrue(parts[-2].endswith("/apps/demo/app/AppRun"))


if __name__ == "__main__":
    unittest.main()
