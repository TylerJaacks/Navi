import sys
sys.path.insert(0, '.')
from navi import nitrofs
rom = "Kuruma de DS (Japan).nds"
d = nitrofs.read_file(rom, "/font/font_1212d.bin"); R = 72
def show(idxs):
    gl = []
    for i in idxs:
        g = d[i*R:(i+1)*R]; nib = []
        for b in g: nib += [b & 15, b >> 4]
        gl.append([''.join(' .:-=+*#'[v] for v in nib[y*12:(y+1)*12]) for y in range(12)])
    print('   '.join(f'{i:<12}' for i in idxs))
    for y in range(12): print(' | '.join(g[y] for g in gl))
if __name__ == '__main__':
    a = [int(x) for x in sys.argv[1:]]
    for i in range(0, len(a), 8): show(a[i:i+8])
