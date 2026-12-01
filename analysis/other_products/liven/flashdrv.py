import os
import json,re,sys,collections
O=os.environ.get('OTHER_OUT', 'work/other/liven')
for b in sys.argv[1:]:
    j=json.load(open(f'{O}/{b}.fm.json'))
    pa=[int(t['b'],16) for t in j['transferred'] if t['name'].endswith('put_address')][0]
    calls=collections.defaultdict(list)
    for l in open(f'{O}/{b}.dis'):
        m=re.match(r'([0-9a-f]{8}):.*\b(callp|b) \.S[12] ([0-9a-f]{8}) ',l)
        if m and (m.group(2)=='callp'):
            calls[int(m.group(3),16)].append(int(m.group(1),16))
    print('==',b,'put_address',hex(pa))
    for t in sorted(calls):
        if pa-0x100<=t<pa+0xc00:
            c=calls[t]; ext=[x for x in c if not (pa-0x100<=x<pa+0xc00)]
            print(f'  {t:#x} callers {len(c)} ext {len(ext)}', [hex(x) for x in ext[:40]])
