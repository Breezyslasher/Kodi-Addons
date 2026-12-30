LOGINFO=1; LOGERROR=2; LOGDEBUG=0
def log(msg, level=0): pass
def translatePath(p): return p
class Monitor(object):
    def waitForAbort(self, t=0): return False
    def abortRequested(self): return False

CONDITIONS = {}
def getCondVisibility(cond):
    return CONDITIONS.get(cond, False)


class Actor(object):
    """xbmc.Actor, for setCast."""

    def __init__(self, name="", role="", order=-1, thumbnail=""):
        self.name = name
        self.role = role
        self.order = order
        self.thumbnail = thumbnail


class Player(object):
    """xbmc.Player: subclassed by the service for onPlayBackEnded."""

    played = []

    def __init__(self):
        pass

    def isPlayingVideo(self):
        return False

    def play(self, item="", listitem=None, windowed=False, startpos=-1):
        Player.played.append((item, listitem))
