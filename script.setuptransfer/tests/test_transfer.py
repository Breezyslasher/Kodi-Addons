"""Tests for the backup/restore logic (no Kodi needed).

    python3 -m unittest discover -s tests
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import unittest.mock
import zipfile
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "lib"))
import transfer  # noqa: E402

SELF = "script.setuptransfer"


def write(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def addon(root, addon_id, platform="all", extra=()):
    write(os.path.join(root, addon_id, "addon.xml"),
          '<addon id="%s" version="1.0" name="%s"><extension point="xbmc.addon.metadata">'
          '<platform>%s</platform></extension></addon>' % (addon_id, addon_id.upper(), platform))
    for rel in extra:
        write(os.path.join(root, addon_id, rel))


def make_db(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("create table t (v text)")
    con.execute("insert into t values (?)", (value,))
    con.commit()
    con.close()


def db_value(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("select v from t").fetchone()[0]
    finally:
        con.close()


GUI = """<settings version="2">
    <setting id="lookandfeel.skin">%s</setting>
    <setting id="audiooutput.audiodevice">%s</setting>
    %s
</settings>
"""


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        # The old device
        self.src = {"addons": os.path.join(t, "old", "addons"), "userdata": os.path.join(t, "old", "userdata")}
        a, u = self.src["addons"], self.src["userdata"]
        addon(a, "plugin.video.foo", extra=["resources/lib/x.py"])
        addon(a, "skin.cool")
        addon(a, "repository.foo")
        addon(a, "script.module.crypto", extra=["lib/_aes.cpython-311-x86_64-linux-gnu.so"])
        addon(a, "inputstream.thing", platform="windx")
        addon(a, SELF)
        write(os.path.join(a, "packages", "plugin.video.foo-1.0.zip"))
        write(os.path.join(a, "temp", "junk"))
        write(os.path.join(a, "plugin.video.foo", "resources", "lib", "x.pyc"))
        write(os.path.join(u, "guisettings.xml"), GUI % ("skin.cool", "WASAPI:{abc}", ""))
        write(os.path.join(u, "sources.xml"), "<sources/>")
        write(os.path.join(u, "addon_data", "plugin.video.foo", "settings.xml"), "<settings><setting id='token'>secret</setting></settings>")
        write(os.path.join(u, "addon_data", "skin.cool", "settings.xml"), "<settings/>")
        write(os.path.join(u, "Thumbnails", "0", "abc.jpg"))
        make_db(os.path.join(u, "Database", "MyVideos121.db"), "watched")
        make_db(os.path.join(u, "Database", "Textures13.db"), "thumbs")
        self.backups = os.path.join(u, "backups")  # a backup folder inside userdata
        write(os.path.join(self.backups, "old.zip"))
        self.zip = os.path.join(t, "setup.zip")

        # The new device: a fresh Kodi 22 install, the add-on already installed
        self.dst = {"addons": os.path.join(t, "new", "addons"), "userdata": os.path.join(t, "new", "userdata")}
        addon(self.dst["addons"], SELF, extra=["NEW_VERSION"])
        write(os.path.join(self.dst["userdata"], "guisettings.xml"),
              GUI % ("skin.estuary", "ALSA:hdmi:CARD=PCH,DEV=0",
                     '<setting id="videoscreen.resolution">16</setting>'))
        make_db(os.path.join(self.dst["userdata"], "Database", "MyVideos131.db"), "empty")

    def tearDown(self):
        self.tmp.cleanup()

    def do_backup(self, **kw):
        return transfer.backup(self.src, self.zip, {"platform": "windows-x86_64", "device": "Old"},
                               exclude=[self.backups], **kw)

    def test_backup_contents(self):
        m = self.do_backup()
        with zipfile.ZipFile(self.zip) as zf:
            names = set(zf.namelist())
            self.assertEqual(json.loads(zf.read("manifest.json"))["device"], "Old")
        self.assertIn("addons/plugin.video.foo/resources/lib/x.py", names)
        self.assertIn("userdata/addon_data/plugin.video.foo/settings.xml", names)
        self.assertIn("userdata/Database/MyVideos121.db", names)
        for gone in ("addons/packages/plugin.video.foo-1.0.zip", "addons/temp/junk",
                     "addons/plugin.video.foo/resources/lib/x.pyc",
                     "userdata/Thumbnails/0/abc.jpg", "userdata/Database/Textures13.db",
                     "userdata/backups/old.zip"):
            self.assertNotIn(gone, names)
        native = {a["id"]: a["platform_specific"] for a in m["addons"]}
        self.assertEqual(native, {"plugin.video.foo": False, "skin.cool": False, "repository.foo": False,
                                  "script.module.crypto": True, "inputstream.thing": True, SELF: False})
        self.assertFalse(os.path.exists(self.zip + ".part"))

    def test_backup_with_thumbnails(self):
        self.do_backup(include_thumbnails=True)
        with zipfile.ZipFile(self.zip) as zf:
            names = zf.namelist()
        self.assertIn("userdata/Thumbnails/0/abc.jpg", names)
        self.assertIn("userdata/Database/Textures13.db", names)

    def test_cancel_leaves_nothing(self):
        def progress(done, total, name):
            if done:
                raise transfer.Cancelled()
        with self.assertRaises(transfer.Cancelled):
            self.do_backup(progress=progress)
        self.assertFalse(os.path.exists(self.zip))
        self.assertFalse(os.path.exists(self.zip + ".part"))

    def test_restore_on_another_kind_of_device(self):
        self.do_backup()
        manifest = transfer.read_manifest(self.zip)
        skip, reinstall = transfer.plan_restore(manifest, "linux-x86_64", SELF)
        self.assertEqual(sorted(reinstall), ["inputstream.thing", "script.module.crypto"])
        guisettings = os.path.join(self.dst["userdata"], "guisettings.xml")
        kept = transfer.device_settings(guisettings)
        written, failed = transfer.restore(self.zip, self.dst, skip)
        transfer.keep_settings(guisettings, kept)
        self.assertEqual(failed, [])

        a, u = self.dst["addons"], self.dst["userdata"]
        self.assertTrue(os.path.exists(os.path.join(a, "plugin.video.foo", "resources", "lib", "x.py")))
        self.assertFalse(os.path.exists(os.path.join(a, "script.module.crypto")))
        self.assertFalse(os.path.exists(os.path.join(a, "inputstream.thing")))
        self.assertTrue(os.path.exists(os.path.join(a, SELF, "NEW_VERSION")))  # own copy untouched
        with open(os.path.join(u, "addon_data", "plugin.video.foo", "settings.xml")) as f:
            self.assertIn("secret", f.read())
        # The older library database replaces the new device's empty newer one
        self.assertEqual(db_value(os.path.join(u, "Database", "MyVideos121.db")), "watched")
        self.assertFalse(os.path.exists(os.path.join(u, "Database", "MyVideos131.db")))
        # Skin from the backup, audio and resolution from this device
        s = {e.get("id"): e.text for e in ET.parse(guisettings).getroot().iter("setting")}
        self.assertEqual(s["lookandfeel.skin"], "skin.cool")
        self.assertEqual(s["audiooutput.audiodevice"], "ALSA:hdmi:CARD=PCH,DEV=0")
        self.assertEqual(s["videoscreen.resolution"], "16")
        self.assertEqual(sum(1 for e in ET.parse(guisettings).getroot().iter("setting")
                             if e.get("id") == "audiooutput.audiodevice"), 1)
        leftovers = [f for d, _, fs in os.walk(self.tmp.name) for f in fs if f.endswith(".restore-tmp")]
        self.assertEqual(leftovers, [])

    def test_device_setting_at_default_here_is_dropped(self):
        gs = os.path.join(self.tmp.name, "g.xml")
        write(gs, GUI % ("skin.estuary", "X", ""))
        kept = transfer.device_settings(gs)
        self.assertIsNone(kept["videoscreen.resolution"])
        write(gs, GUI % ("skin.cool", "Y", '<setting id="videoscreen.resolution">9</setting>'))
        transfer.keep_settings(gs, kept)
        ids = {e.get("id"): e.text for e in ET.parse(gs).getroot().iter("setting")}
        self.assertNotIn("videoscreen.resolution", ids)
        self.assertEqual(ids["audiooutput.audiodevice"], "X")

    def test_same_kind_of_device_restores_everything(self):
        self.do_backup()
        skip, reinstall = transfer.plan_restore(transfer.read_manifest(self.zip), "windows-x86_64", SELF)
        self.assertEqual((skip, reinstall), ({SELF}, []))

    def test_rejects_unsafe_and_foreign_zips(self):
        bad = os.path.join(self.tmp.name, "bad.zip")
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"format": 1}))
            zf.writestr("userdata/ok.txt", "fine")
            zf.writestr("userdata/../../evil.txt", "no")
        with self.assertRaises(transfer.TransferError):
            transfer.restore(bad, self.dst)
        self.assertFalse(os.path.exists(os.path.join(self.dst["userdata"], "ok.txt")))  # nothing written

        other = os.path.join(self.tmp.name, "other.zip")
        with zipfile.ZipFile(other, "w") as zf:
            zf.writestr("readme.txt", "hi")
        with self.assertRaises(transfer.TransferError):
            transfer.read_manifest(other)
        with zipfile.ZipFile(other, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"format": 99}))
        with self.assertRaises(transfer.TransferError):
            transfer.read_manifest(other)

    def test_open_database_snapshot(self):
        path = os.path.join(self.src["userdata"], "Database", "MyVideos121.db")
        con = sqlite3.connect(path)
        con.execute("begin immediate")
        con.execute("insert into t values ('uncommitted')")
        try:
            self.do_backup()
        finally:
            con.rollback()
            con.close()
        out = os.path.join(self.tmp.name, "x.db")
        with zipfile.ZipFile(self.zip) as zf, open(out, "wb") as f:
            f.write(zf.read("userdata/Database/MyVideos121.db"))
        self.assertEqual(db_value(out), "watched")

    def test_programs_without_extension_are_platform_specific(self):
        a = self.src["addons"]
        addon(a, "service.system.docker")
        path = os.path.join(a, "service.system.docker", "bin", "dockerd")
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as f:
            f.write(b"\x7fELF\x02\x01\x01" + b"\0" * 64)
        addon(a, "script.plain", extra=["LICENSE", "resources/data/words"])
        info = {x["id"]: x["platform_specific"] for x in transfer.list_addons(a)}
        self.assertTrue(info["service.system.docker"])
        self.assertFalse(info["script.plain"])

    def test_deep_addons_go_elsewhere(self):
        addon(self.src["addons"], "plugin.video.deep", extra=["a/b/c/d/e/f/x.py"])
        self.do_backup()
        depths = transfer.addon_depths(self.zip)
        self.assertEqual(depths["plugin.video.deep"], 8)
        self.assertEqual(depths["skin.cool"], 2)
        other = os.path.join(self.tmp.name, "kodi-addons")
        transfer.restore(self.zip, self.dst, {SELF}, deep_addons={"plugin.video.deep": other})
        self.assertTrue(os.path.exists(os.path.join(other, "plugin.video.deep", "a", "b", "c", "d", "e", "f", "x.py")))
        self.assertTrue(os.path.exists(os.path.join(other, "plugin.video.deep", "addon.xml")))
        self.assertFalse(os.path.exists(os.path.join(self.dst["addons"], "plugin.video.deep")))
        self.assertTrue(os.path.exists(os.path.join(self.dst["addons"], "skin.cool", "addon.xml")))

    def test_restore_where_rename_over_a_file_fails(self):
        self.do_backup()
        write(os.path.join(self.dst["userdata"], "sources.xml"), "<old/>")
        real = os.replace

        def no_replace_over(src, dst):
            if os.path.exists(dst):
                raise OSError(17, "exists")
            real(src, dst)
        with unittest.mock.patch("os.replace", no_replace_over):
            written, failed = transfer.restore(self.zip, self.dst, {SELF})
        self.assertEqual(failed, [])
        with open(os.path.join(self.dst["userdata"], "sources.xml")) as f:
            self.assertEqual(f.read(), "<sources/>")

    def test_human_size(self):
        self.assertEqual(transfer.human_size(10), "10 B")
        self.assertEqual(transfer.human_size(1536), "1.5 KB")
        self.assertEqual(transfer.human_size(5 << 30), "5.0 GB")


if __name__ == "__main__":
    unittest.main()
