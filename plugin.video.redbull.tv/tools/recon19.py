"""Recon 19: is there programme information inside the 24/7 streams, or in
the player's init / cornerbug calls (seen in the owner's HAR)? v3/epg has
answered 404 since about 2026-12-03."""
import collections, json, re, urllib.parse, urllib.request, urllib.error
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
API = 'https://api.redbull.tv/v3/'
CHANNELS = [('linear-borb', 'World of Red Bull'),
            ('rrn:content:video-channels:c81f8686-ab67-4965-ba04-5f6658bb96cc', 'World of Red Bull (channel id)'),
            ('rrn:content:video-channels:e0e6dee0-8c39-4de1-9488-72828468efe0', 'Padel'),
            ('rrn:content:video-channels:ee30c528-32b1-4604-8976-e3bcee4ae7f0', 'Bike'),
            ('rrn:content:video-channels:870bcfa8-62b1-4e84-9c85-39f083df368a', 'Adventure'),
            ('rrn:content:video-channels:fd4ed3c9-1800-477b-9909-53255da06632', 'Motorsports'),
            ('rrn:content:video-channels:2f6afaec-7ade-4fb8-961a-a51aa8279a99', 'Surfing'),
            ('rrn:content:video-channels:5021f46c-6f34-4f51-ba1f-967f2885ac97', 'Skateboarding'),
            ('rrn:content:video-channels:f4aa4fe4-5ce6-4b1c-a60b-abc6f21f16d0', 'Winter'),
            ('rrn:content:video-channels:69a66f02-21fd-42a1-be5b-6965541cfe6a', 'Action Reel')]


def get(url, headers=None):
    h = {'User-Agent': UA, 'Origin': 'https://www.redbull.tv', 'Referer': 'https://www.redbull.tv/'}
    h.update(headers or {})
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30)
        return r.getcode(), r.geturl(), r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, url, e.read().decode('utf-8', 'replace')[:400]


def tags(text):
    """Every #EXT tag name with a count, plus the interesting ones in full."""
    names = collections.Counter(m.group(1) for m in re.finditer(r'^#(EXT[\w-]*)', text, re.M))
    keep = [l for l in text.splitlines() if re.match(r'#EXT-X-(DATERANGE|PROGRAM-DATE-TIME|CUE|SCTE|ASSET|SESSION-DATA|'
                                                       r'PLACEMENT|SPLICE|TITLE)|#EXTINF:[^,]*,.+', l)]
    return dict(names), keep[:12]


st, _, b = get(API + 'session?category=smart_tv&os_family=android')
tok = json.loads(b)['token']
for uid, name in CHANNELS:
    print('\n################', name, uid[-12:])
    st, url, master = get('https://dms.redbull.tv/v3/%s/%s/playlist.m3u8' % (uid, tok))
    print('master', st, urllib.parse.urlsplit(url).netloc, len(master))
    if st != 200:
        print('  ', master[:200])
        continue
    names, keep = tags(master)
    print('  master tags', names)
    for k in keep:
        print('   ', k[:220])
    variants = [l for l in master.splitlines() if l and not l.startswith('#')]
    media = re.findall(r'URI="([^"]+)"', master)
    for v in (variants[:1] + media[:2]):
        st, _, pl = get(urllib.parse.urljoin(url, v))
        names, keep = tags(pl)
        print('  media playlist', st, v.split('?')[0][-50:], names)
        for k in keep:
            print('   ', k[:240])
    if uid.startswith('rrn:'):
        for path in ('init/v1/rbtv/en_US/us/personal_computer/http/' + uid, 'cornerbug/v1/rbtv/en_US/US/' + uid):
            st, _, body = get('https://play.redbull.com/' + path)
            print('  play.redbull.com', path.split('/')[0], st, body[:700].replace('\n', ' '))
