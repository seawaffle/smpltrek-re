import os
import re,sys,collections,bisect
O=os.environ.get('OTHER_OUT', 'work/other/liven')
b=sys.argv[1]; getters=[int(x,16) for x in sys.argv[2:]]
ins=[]
for l in open(f'{O}/{b}.dis'):
    m=re.match(r'([0-9a-f]{8}):\t[0-9a-f]+ +\t(.*)',l)
    if m: ins.append((int(m.group(1),16),m.group(2)))
addr=[a for a,_ in ins]
calls=[]; targets=set()
for a,t in ins:
    m=re.search(r'\b(callp|b) \.S[12] ([0-9a-f]{8})',t)
    if m: calls.append((a,int(m.group(2),16))); targets.add(int(m.group(2),16))
def const(f):
    i=bisect.bisect_left(addr,f)
    if i>=len(ins) or addr[i]!=f: return None
    t0=ins[i][1]
    if not re.match(r'bnop \.S2 b3,\d',t0): return None
    v=None
    for a,t in ins[i+1:i+4]:
        if a in targets and v is not None: break
        m=re.match(r'(?:\|\| )?mvk \.\w+ (-?\d+),a4',t)
        if m: v=int(m.group(1))&0xffffffff if v is None else v; continue
        m=re.match(r'(?:\|\| )?mvkh \.\w+ (\d+),a4',t)
        if m and v is not None: v=(int(m.group(1))&0xffff0000)|(v&0xffff); continue
        m=re.match(r'(?:\|\| )?set \.\w+ a4,(\d+),(\d+),a4',t)
        if m and v is not None: v|=((1<<(int(m.group(2))+1))-1)&~((1<<int(m.group(1)))-1); continue
        if t.startswith('<fetch') or t.startswith('nop'): continue
        break
    return v
ts=sorted(targets)
for g in getters:
    sites=[a for a,t in calls if t==g]
    seen=collections.Counter()
    for s in sites:
        # callers within +-0x180 of the site
        for a,t in calls:
            if abs(a-s)<0x180 and t!=g:
                c=const(t)
                if c is not None: seen[(t,c)]+=1
    print(b,hex(g),'sites',len(sites))
    for (t,c),n in sorted(seen.items()): print(f'    {t:#x} -> {c:#x} ({c})  x{n}')
