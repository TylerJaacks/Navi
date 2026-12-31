"""Summarise re/out/bt_hci.log without the save-flash traffic.  usage: btlog.py [start_line]"""
import sys
L = open('re/out/bt_hci.log').read().splitlines()
start = int(sys.argv[1]) if len(sys.argv) > 1 else 0
def flash(l):
    b = l.split()
    if b[0] == '>' and b[1] == '01': return b[3] == 'FC' and b[2] in ('ED', 'EE', 'EC')
    if b[0] == '<' and b[1:3] == ['04', '0E']: return b[6] == 'FC' and b[5] in ('ED', 'EE', 'EC')
    return False
n = 0
for i, l in enumerate(L[start:], start):
    if l[0] != '#' and flash(l): continue
    print(i, l[:150]); n += 1
print('lines', len(L), 'shown', n)
