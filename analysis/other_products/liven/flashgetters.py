import os
import re,sys,collections
O=os.environ.get('OTHER_OUT', 'work/other/liven')
for b in sys.argv[1:]:
    lines=open(f'{O}/{b}.dis').read().splitlines()
    ins=[]
    for l in lines:
        m=re.match(r'([0-9a-f]{8}):\t[0-9a-f]+ +\t(.*)',l)
        if m: ins.append((int(m.group(1),16),m.group(2)))
    targets=collections.Counter()
    for a,t in ins:
        for m in re.finditer(r'\b(?:callp|b|bnop) \.S[12] ([0-9a-f]{8})',t): targets[int(m.group(1),16)]+=1
    print('==',b)
    lo={}
    for i,(a,t) in enumerate(ins):
        m=re.search(r'mvk \.S[12] (-?\d+),(\w+)',t)
        if m: lo[m.group(2)]=(int(m.group(1))&0xffff,i)
        m=re.search(r'mvkh \.S[12] (\d+),(\w+)',t)
        if m and m.group(2) in lo and i-lo[m.group(2)][1]<6:
            v=(int(m.group(1))&0xffff0000)|lo[m.group(2)][0]
            if 0x10000<=v<0x1000000 and v%0x1000==0:
                # context: nearest preceding call target within 8 insns
                ctx=[x for x in ins[max(0,i-6):i+4]]
                fs=[x[0] for x in ins[max(0,i-8):i+1] if x[0] in targets]
                sh=[re.search(r'shl \.S\d\w* a4,(\d+)',x[1]) for x in ctx]
                sh=[s.group(1) for s in sh if s]
                ret=any('b3' in x[1] and ('bnop' in x[1] or ' b ' in x[1]) for x in ctx)
                print(f'  {v:#9x} at {a:#x} fn {[hex(f)+"x"+str(targets[f]) for f in fs]} shl {sh} ret {ret}')
