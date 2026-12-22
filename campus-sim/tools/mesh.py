"""Small, flat-shaded OBJ writer. Group triangles by material to limit draw calls."""
from collections import defaultdict
from math import cos, sin, tau, sqrt


def key(p):
    return tuple(round(t, 5) for t in p)


class Mesh:
    def __init__(self):
        self.vertices = {}
        self.normals = {}
        self.faces = defaultdict(list)

    def face(self, colour, *pts):
        a, b, c = pts[:3]
        u, v = [[s-t for s, t in zip(p, a)] for p in (b, c)]
        n = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
        length = sqrt(sum(t*t for t in n))
        normal = key(t/length for t in n)
        ni = self.normals.setdefault(normal, len(self.normals)+1)
        ids = [self.vertices.setdefault(key(p), len(self.vertices)+1) for p in pts]
        for i in range(1, len(ids)-1):
            self.faces[colour].append((ni, ids[0], ids[i], ids[i+1]))

    def join(self, colour, bottom, top):
        self.face(colour, *reversed(bottom))
        self.face(colour, *top)
        for i in range(len(top)):
            self.face(colour, bottom[i-1], bottom[i], top[i], top[i-1])

    def box(self, colour, x, y, z, w, d, h):
        def layer(t):
            return [(x+i*w/2, y+j*d/2, z+t*h/2)
                    for i, j in [(-1,-1), (1,-1), (1,1), (-1,1)]]
        self.join(colour, layer(-1), layer(1))

    def taper(self, colour, x, y, z, low, high, height, sides=10):
        def ring(r, level):
            return [(x+r*cos(i*tau/sides), y+r*sin(i*tau/sides), level)
                    for i in range(sides)]
        self.join(colour, ring(low,z), ring(high,z+height))

    def write(self, path):
        with path.open('w') as out:
            print('mtllib campus.mtl', file=out)
            for prefix, points in [('v',self.vertices), ('vn',self.normals)]:
                for p in points:
                    print(prefix, *p, file=out)
            for colour, faces in self.faces.items():
                print('usemtl', 'm'+colour, file=out)
                for n,a,b,c in faces:
                    print(f'f {a}//{n} {b}//{n} {c}//{n}', file=out)


def materials(path, colours):
    with path.open('w') as out:
        for i, colour in enumerate(sorted(colours)):
            if i:
                print(file=out)
            rgb = ' '.join(f'{v/255:.4f}' for v in bytes.fromhex(colour))
            print(f'newmtl m{colour}\nKa {rgb}\nKd {rgb}\nKs 0.03 0.03 0.03', file=out)
