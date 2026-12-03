"""Recon 20: the 24/7 channels' cornerbug markers name the programme on now
and next by asset id (AA-...), with times. Can an asset id become a title?"""
import json, urllib.parse, urllib.request, urllib.error
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
API = 'https://api.redbull.tv/v3/'
CH = 'rrn:content:video-channels:ee30c528-32b1-4604-8976-e3bcee4ae7f0'   # Bike


def get(url, headers=None):
    h = {'User-Agent': UA, 'Origin': 'https://www.redbull.tv', 'Referer': 'https://www.redbull.tv/'}
    h.update(headers or {})
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30)
        return r.getcode(), r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')[:300]


st, b = get(API + 'session?category=smart_tv&os_family=android')
tok = json.loads(b)['token']
st, b = get('https://play.redbull.com/cornerbug/v1/rbtv/en_US/US/' + CH)
marks = [m for m in json.loads(b)['corner_bug_markers'] if m['id'] != 'buffer_marker']
print('markers', [(m['id'], m['start_time'][11:19], m['end_time'][11:19]) for m in marks])
for m in marks[:2]:
    aid = m['id'].replace('_marker', '')
    q = urllib.parse.quote(aid, safe='')
    print('\n==========', aid)
    for label, url, h in (
            ('v3 products', API + 'products/' + q, {'Authorization': tok}),
            ('v3 search', API + 'search?q=' + q + '&limit=5&offset=0', {'Authorization': tok}),
            ('tv-api products', 'https://tv-api.redbull.com/products/v5.3/rbtv/en_US/us/' + q, None),
            ('tv-api asset', 'https://tv-api.redbull.com/assets/v1/rbtv/en_US/us/' + q, None),
            ('play init', 'https://play.redbull.com/init/v1/rbtv/en_US/us/personal_computer/http/' + q, None),
            ('dms', 'https://dms.redbull.tv/v3/%s/%s/playlist.m3u8' % (q, tok), None),
            ('rrn videos', 'https://tv-api.redbull.com/products/v5.3/rbtv/en_US/us/rrn:content:videos:' + q, None),
            ('rbmh asset', 'https://www.redbull.com/v3/api/graphql/v1/v3/query/en-INT>en-INT?filter[type]=videos&filter[assetId]=' + q, None),
            ('rb cms', 'https://www.redbull.com/v3/api/custom/media/v1/asset/' + q, None),
    ):
        st, body = get(url, h)
        print('  %-16s %s %s' % (label, st, body[:260].replace('\n', ' ')))
