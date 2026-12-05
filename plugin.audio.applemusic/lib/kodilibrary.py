"""Your Apple Music library songs in Kodi's music library, written straight
into Kodi's music database the way PlexKodiConnect does it (its
kodi_db/music.py), not through Kodi's music scanner. The scanner drops an
add-on item's artwork and crawled this addon's menus (builds 82-94).

Every song is filed under one path, LIB_PATH, as
"?action=play&id=..." (Kodi plays path + file name). Kodi's "Update
library" rescans every path in its database (CMusicInfoScanner::Start ->
GetPaths), but skips one whose stored hash equals the hash of its listing
(DoScan); the addon answers LIB_PATH with an empty listing, whose hash is
"", and the path is stored with strHash "", so Kodi never rescans or
drops these songs. Clean library keeps them too: it drops songs whose file
doesn't exist, and a plugin:// file always exists (CPluginFile::Exists).

What this addon added is recorded in RECORD_FILE (Kodi's ids), so Remove
takes out exactly that and nothing from your other music."""

import os
import re
import sqlite3
import time
from urllib.parse import urlencode

import xbmcvfs

from . import kodiutils

LIB_PATH = "plugin://plugin.audio.applemusic/kodilib/"
RECORD_FILE = "kodi_library.json"


class KodiLibraryError(Exception):
    pass


def database_file():
    """Kodi's newest music database, MyMusicNN.db (as PlexKodiConnect
    picks it: the highest version present)."""
    folder = xbmcvfs.translatePath("special://database/")
    best = None
    for name in os.listdir(folder):
        m = re.match(r"^MyMusic(\d+)\.db$", name)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), name)
    if not best:
        raise KodiLibraryError("Kodi's music database was not found")
    return os.path.join(folder, best[1])


def shared_database():
    """Whether Kodi's music library lives on a MySQL/MariaDB server
    (advancedsettings.xml <musicdatabase>), which this can't write."""
    path = xbmcvfs.translatePath("special://userdata/advancedsettings.xml")
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return False
    block = re.search(r"<musicdatabase>(.*?)</musicdatabase>", text, re.S)
    return bool(block and re.search(r"<type>\s*mysql\s*</type>", block.group(1), re.I))


def _backup(db_file):
    """A copy of Kodi's music database before it is changed, in this
    addon's profile folder (the latest one only). sqlite's backup reads a
    consistent copy even while Kodi has the file open."""
    target = os.path.join(kodiutils.profile_dir(), os.path.basename(db_file) + ".backup")
    src = sqlite3.connect(db_file, timeout=30)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    kodiutils.log("Kodi library: backed up %s to the addon's profile folder" % os.path.basename(db_file))


def _connect(db_file):
    conn = sqlite3.connect(db_file, timeout=30, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")      # waits for Kodi, then holds the write lock
    return conn


def _columns(cur, table):
    return {row[1] for row in cur.execute("PRAGMA table_info(%s)" % table)}


def _insert(cur, cols, table, row):
    """INSERT with only the columns this Kodi version has."""
    row = {k: v for k, v in row.items() if k in cols[table]}
    cur.execute("INSERT INTO %s (%s) VALUES (%s)" % (table, ", ".join(row), ", ".join("?" * len(row))),
                list(row.values()))
    return cur.lastrowid


def _kodi_date(iso):
    """Apple's "2024-05-01T12:34:56Z" as Kodi stores dates."""
    if not iso:
        return time.strftime("%Y-%m-%d %H:%M:%S")
    return iso.replace("T", " ").replace("Z", "")[:19]


def _art(cur, media_id, media_type, kind, url_):
    if not url_:
        return
    cur.execute("DELETE FROM art WHERE media_id = ? AND media_type = ? AND type = ?", (media_id, media_type, kind))
    cur.execute("INSERT INTO art (media_id, media_type, type, url) VALUES (?, ?, ?, ?)",
                (media_id, media_type, kind, url_))


def song_file(res, catalog_id, lib):
    """The file name stored for a song: the addon's play address, minus
    LIB_PATH."""
    return "?" + urlencode(dict(action="play", id=res.get("id", ""), cid=catalog_id or "", lib=1 if lib else 0))


def _empty_record():
    return {"songs": {}, "albums": {}, "artists": {}, "genres": {}}


def sync(songs, artist_art, progress=None):
    """Make Kodi's library hold exactly these library songs: add new ones,
    take out ones no longer in your Apple Music library. songs is a list of
    dicts (id, file, title, artist, album, album_artist, genres, track,
    disc, duration, date, added, thumb); artist_art maps an artist's name to
    a picture. Returns (added, removed, total)."""
    db_file = database_file()
    _backup(db_file)
    record = kodiutils.read_json(RECORD_FILE, None) or _empty_record()
    conn = _connect(db_file)
    try:
        cur = conn.cursor()
        cols = {t: _columns(cur, t) for t in ("artist", "album", "song", "album_artist", "song_artist",
                                             "song_genre", "genre", "path")}

        # The one path every song is filed under, with the empty hash (see
        # the module notes).
        row = cur.execute("SELECT idPath FROM path WHERE strPath = ?", (LIB_PATH,)).fetchone()
        if row:
            path_id = row[0]
            cur.execute("UPDATE path SET strHash = '' WHERE idPath = ?", (path_id,))
        else:
            path_id = _insert(cur, cols, "path", {"strPath": LIB_PATH, "strHash": ""})

        # Forget recorded rows Kodi no longer has (e.g. its own Clean).
        have = {r[0] for r in cur.execute("SELECT idSong FROM song WHERE idPath = ?", (path_id,))}
        record["songs"] = {k: v for k, v in record["songs"].items() if v in have}
        have_albums = {r[0] for r in cur.execute("SELECT idAlbum FROM album")}
        record["albums"] = {k: v for k, v in record["albums"].items() if v in have_albums}
        have_artists = {r[0] for r in cur.execute("SELECT idArtist FROM artist")}
        record["artists"] = {k: v for k, v in record["artists"].items() if v[0] in have_artists}

        wanted = {s["id"]: s for s in songs}
        removed = 0
        for lib_id in [k for k in record["songs"] if k not in wanted]:
            # Kodi's tgrDeleteSong trigger takes its artist, genre and art links.
            cur.execute("DELETE FROM song WHERE idSong = ?", (record["songs"].pop(lib_id),))
            removed += 1

        def artist_id(name):
            name = name or "[Missing Tag]"
            key = name.lower()
            if key in record["artists"]:
                return record["artists"][key][0]
            found = cur.execute("SELECT idArtist FROM artist WHERE strArtist = ? COLLATE NOCASE",
                                (name,)).fetchone()
            if found:       # already in Kodi (your own music): shared, never removed
                record["artists"][key] = [found[0], False]
            else:
                new = _insert(cur, cols, "artist", {"strArtist": name, "strSortName": None,
                                                    "dateAdded": time.strftime("%Y-%m-%d %H:%M:%S")})
                record["artists"][key] = [new, True]
                _art(cur, new, "artist", "thumb", artist_art.get(name))
            return record["artists"][key][0]

        def genre_id(name):
            key = name.lower()
            if key in record["genres"]:
                return record["genres"][key][0]
            found = cur.execute("SELECT idGenre FROM genre WHERE strGenre = ? COLLATE NOCASE", (name,)).fetchone()
            record["genres"][key] = [found[0], False] if found else [
                _insert(cur, cols, "genre", {"strGenre": name}), True]
            return record["genres"][key][0]

        def album_id(s):
            # Albums are this addon's own, never merged into one of yours
            # with the same name (removal deletes them whole).
            key = "%s\n%s" % (s["album"].lower(), s["album_artist"].lower())
            if key in record["albums"]:
                return record["albums"][key]
            new = _insert(cur, cols, "album", {
                "strAlbum": s["album"] or "[Unknown album]", "strArtistDisp": s["album_artist"],
                "strGenres": " / ".join(s["genres"]), "strReleaseDate": s["date"], "strOrigReleaseDate": s["date"],
                "bCompilation": 1 if s["album_artist"].lower() == "various artists" else 0,
                "strReleaseType": "album", "strType": "", "dateAdded": s["added"]})
            cur.execute("INSERT OR IGNORE INTO album_artist (idArtist, idAlbum, iOrder, strArtist) VALUES (?, ?, 0, ?)",
                        (artist_id(s["album_artist"]), new, s["album_artist"]))
            _art(cur, new, "album", "thumb", s["thumb"])
            record["albums"][key] = new
            return new

        new_songs = [s for s in songs if s["id"] not in record["songs"]]
        for n, s in enumerate(new_songs):
            if progress and n % 50 == 0 and progress(n, len(new_songs)):
                break
            idalbum = album_id(s)
            idsong = _insert(cur, cols, "song", {
                "idAlbum": idalbum, "idPath": path_id, "strArtistDisp": s["artist"],
                "strGenres": " / ".join(s["genres"]), "strTitle": s["title"],
                "iTrack": (s["disc"] << 16) + s["track"], "iDuration": s["duration"],
                "strReleaseDate": s["date"], "strOrigReleaseDate": s["date"], "strFileName": s["file"],
                "iTimesPlayed": 0, "iStartOffset": 0, "iEndOffset": 0, "rating": 0, "userrating": 0,
                "iBitRate": 256000, "iSampleRate": 44100, "iChannels": 2, "dateAdded": s["added"]})
            cur.execute("INSERT OR IGNORE INTO song_artist (idArtist, idSong, idRole, iOrder, strArtist) "
                        "VALUES (?, ?, 1, 0, ?)", (artist_id(s["artist"]), idsong, s["artist"]))
            for order, g in enumerate(s["genres"]):
                cur.execute("INSERT OR IGNORE INTO song_genre (idGenre, idSong, iOrder) VALUES (?, ?, ?)",
                            (genre_id(g), idsong, order))
            record["songs"][s["id"]] = idsong
        added = sum(1 for s in new_songs if s["id"] in record["songs"])
        _tidy(cur, record)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    kodiutils.write_json(RECORD_FILE, record)
    kodiutils.log("Kodi library: %d song(s) added, %d removed, %d in all" % (added, removed, len(record["songs"])))
    return added, removed, len(record["songs"])


def _tidy(cur, record):
    """Drop this addon's albums with no songs left, and the artists and
    genres it created that nothing uses any more."""
    # Each delete also checks the row still has the recorded name, in case
    # Kodi deleted ours and gave its id to something of yours since.
    for key, idalbum in list(record["albums"].items()):
        row = cur.execute("SELECT strAlbum FROM album WHERE idAlbum = ?", (idalbum,)).fetchone()
        if not row or (row[0] or "").lower() != key.split("\n")[0] and key.split("\n")[0]:
            del record["albums"][key]       # not ours any more: leave it alone
            continue
        if not cur.execute("SELECT 1 FROM song WHERE idAlbum = ? LIMIT 1", (idalbum,)).fetchone():
            cur.execute("DELETE FROM album WHERE idAlbum = ?", (idalbum,))
            del record["albums"][key]
    for key, (idartist, created) in list(record["artists"].items()):
        if not created:
            continue
        row = cur.execute("SELECT strArtist FROM artist WHERE idArtist = ?", (idartist,)).fetchone()
        if not row or (row[0] or "").lower() != key:
            del record["artists"][key]
            continue
        if not (cur.execute("SELECT 1 FROM song_artist WHERE idArtist = ? LIMIT 1", (idartist,)).fetchone()
                or cur.execute("SELECT 1 FROM album_artist WHERE idArtist = ? LIMIT 1", (idartist,)).fetchone()):
            cur.execute("DELETE FROM artist WHERE idArtist = ?", (idartist,))
            del record["artists"][key]
    for key, (idgenre, created) in list(record["genres"].items()):
        row = cur.execute("SELECT strGenre FROM genre WHERE idGenre = ?", (idgenre,)).fetchone()
        if not row or (row[0] or "").lower() != key:
            del record["genres"][key]
            continue
        if created and not cur.execute("SELECT 1 FROM song_genre WHERE idGenre = ? LIMIT 1", (idgenre,)).fetchone():
            cur.execute("DELETE FROM genre WHERE idGenre = ?", (idgenre,))
            del record["genres"][key]


def remove():
    """Take out everything this addon added. Returns the number of songs."""
    db_file = database_file()
    _backup(db_file)
    record = kodiutils.read_json(RECORD_FILE, None) or _empty_record()
    conn = _connect(db_file)
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT idPath FROM path WHERE strPath = ?", (LIB_PATH,)).fetchone()
        count = 0
        if row:
            # Every song filed under this addon's path, recorded or not.
            count = cur.execute("SELECT COUNT(*) FROM song WHERE idPath = ?", (row[0],)).fetchone()[0]
            cur.execute("DELETE FROM song WHERE idPath = ?", (row[0],))
            cur.execute("DELETE FROM path WHERE idPath = ?", (row[0],))
        record["songs"] = {}
        _tidy(cur, record)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    kodiutils.delete_file(RECORD_FILE)
    kodiutils.log("Kodi library: removed %d song(s)" % count)
    return count
