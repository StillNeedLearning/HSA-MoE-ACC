"""Draw the complete ground material at once so markings never flicker or form steps."""
from math import pi, sin, cos
import cairo
from layout import SITES, ROADS, BLOCKS

WHITE, GOLD, INK = 'fffbe9', 'ffc54c', '233c4b'
PAINT = dict(BASE='117c80', CHARGER='15815c', ZONE_A='235fbb', ZONE_B='be5c24',
             ZONE_C='725499', TOWER='2f6282', MEDBAY='ce4642', DOCK='b66a1b')


def generate(path):
    res = 3072
    canvas = cairo.ImageSurface(cairo.FORMAT_RGB24, res, res)
    c = cairo.Context(canvas)
    c.translate(res/2, res/2)
    c.scale(res/24, -res/24)

    def color(rgb):
        c.set_source_rgb(*(v/255 for v in bytes.fromhex(rgb)))

    def fill(rgb):
        color(rgb)
        c.fill()

    def rect(x, y, w, h, rgb):
        c.rectangle(x-w/2, y-h/2, w, h)
        fill(rgb)

    def disk(x, y, r, rgb):
        c.arc(x, y, r, 0, 2*pi)
        fill(rgb)

    def stroke(points, w, rgb):
        color(rgb)
        c.set_line_width(w)
        c.move_to(*points[0])
        for p in points[1:]:
            c.line_to(*p)
        c.stroke()

    def label(x, y, s, size, rgb=WHITE):
        c.save()
        c.translate(x, y)
        c.scale(1, -1)
        c.select_font_face('DejaVu Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        c.set_font_size(size)
        a, b, w, h, *_ = c.text_extents(s)
        c.move_to(-w/2-a, -h/2-b)
        c.text_path(s)
        fill(rgb)
        c.restore()

    rect(0, 0, 24, 24, '649467')
    # Perimeter walkway, building aprons and loading bay.
    for size, col in [(21.55, 'adc0ad'), (20.54, '709966')]:
        rect(0, 0, size, size, col)
    for i in range(-9, 11):
        rect(0, i-.36, 20.52, .52, '739e69')
    # North lawn and a compass rose visible from an overhead camera.
    rect(-4.88, 8.83, 6.85, 1.38, '477953')
    rect(-4.88, 8.83, 6.67, 1.2, '31585a')
    label(-4.88,8.83,'HSA   CAMPUS',.69)
    disk(-9.36, 8.83, .74, '42764d')
    label(-9.36,9.25,'N',.31)
    for dx, col in [(-.36, WHITE), (.36,GOLD)]:
        c.move_to(-9.36,9.07)
        c.line_to(-9.36+dx,8.35)
        c.line_to(-9.36,8.54)
        fill(col)
    for x, y, w, h in list(BLOCKS.values()) + [
            (8.35, 7.2, 2.7, 2.3), (9.05, -6.85, 1.5, 1.6),
            (-8.4, -6.65, 2.9, 2.55), (-8, -2.18, 2.3, 2.25),
            (9.1, -.94, 2.0, 5.15), (-8.55, 6.65, 1.5, 1.45)]:
        rect(x, y, w+.75, h+.75, 'abb7ac')
        rect(x, y, w+.52, h+.52, 'c6cabe')
        rect(x, y, w+.15, h+.15, '87958f')
    rect(9, -2.6, 2.08, 1.53, GOLD)
    rect(9, -2.6, 1.96, 1.41, '515e66')
    rect(9.55,3,1.12,2.04,'61747c')
    for i in range(6):
        rect(9.55, 2.0+i*.4, 1.12, .042, WHITE)
    # Flush paths and lawns in the southwest quadrant.
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    for p in [[(-6,-3), (0,-3)], [(-3,-6),(-3,0)], [(-8,0),(-8,6)], [(0,8),(6,8),(6,6)]]:
        stroke(p, .48, 'd4cdb1')
    for r, col in [(1.72,'c7cbb6'), (1.61,'e1d5b2'), (1.13,'477953'),
                   (.87,'74a265'), (.58,'417955')]:
        disk(-3,-3,r,col)
    for i in range(32):
        a = pi*i/16
        disk(-3+.98*cos(a),-3+.98*sin(a),.066, GOLD if i%4<2 else WHITE)
    for i in range(8):
        a = pi*i/4
        disk(-3+.29*cos(a),-3+.29*sin(a),.125,'e98853')
    disk(-3,-3,.14,GOLD)
    # Overlapping strokes form continuous road junctions before lane paint is applied.
    for w, col in [(1.62,'c1c9c1'), (1.43,'87948e'), (1.35,'3b4a55'),
                   (1.24,'e1e6d7'), (1.18,'404f5a')]:
        for p in ROADS:
            stroke(p, w, col)
    c.set_line_cap(cairo.LINE_CAP_BUTT)
    c.set_dash([.37, .32])
    for p in ROADS:
        stroke(p, .049, GOLD)
    c.set_dash([])
    # Ten measured metres on the southern straight, from x=-5 to x=+5.
    rect(.5,-8.55,11.33,1.15,'3b4a55')
    rect(0,-8.55,10,.035,'9aabb2')
    for i in range(11):
        x = i-5
        for y in (-8.96,-8.14):
            rect(x,y,.055,.28,WHITE)
        if i in (0,5,10):
            for j in range(8):
                rect(x+(.07 if j%2 else -.07),-9.04+j*.14,.14,.14,WHITE)
        label(x,-9.67,str(i),.29,INK)
    label(.1,-7.47,'10 m',.275,INK)
    for x, y in [(-6,0), (7,-.38), (0,6), (0,-6)]:
        disk(x,y,.52,'404f5a')
        disk(x,y,.21,WHITE)
        disk(x,y,.16,'404f5a')
    for i in range(6):
        for x, y in [(-3,0), (4,-.38), (-3,-6), (3,6)]:
            rect(x, y-.47+i*.188, .51, .097, WHITE)
        for x, y in [(0,3), (0,-3), (7,-3.86)]:
            rect(x-.47+i*.188, y, .097, .51, WHITE)
    for name, (x,y) in SITES.items():
        c.save()
        c.translate(x,y)
        if name == 'BASE':
            for r,col in [(1.34,'aebcb5'), (1.22,INK), (1.07,PAINT[name]),
                          (.91,WHITE), (.83,PAINT[name])]:
                disk(0,0,r,col)
            for _ in range(8):
                rect(0,1.135,.18,.085,GOLD)
                c.rotate(pi/4)
            label(0,.09,'H',1.32)
            label(0,-.57,'BASE',.22)
        else:
            for w,col in [(1.64, INK), (1.53, WHITE), (1.44, PAINT[name])]:
                rect(0,0,w,w,col)
            if name.startswith('ZONE'):
                label(0,.135,name[-1],1.12)
                label(0,-.485,dict(A='LAB',B='POST',C='CARGO')[name[-1]],.22)
            elif name == 'MEDBAY':
                rect(0,.13,.82,.25,WHITE)
                rect(0,.13,.25,.82,WHITE)
                label(0,-.48,'MED',.26)
            elif name == 'CHARGER':
                c.move_to(.06,.6)
                for p in [(-.345,.045),(-.06,.045),(-.16,-.34),(.36,.23),(.05,.23),(.19,.6)]:
                    c.line_to(*p)
                fill(GOLD)
                label(0,-.49,'CHARGE',.222)
            elif name == 'DOCK':
                for dy in [-.15,.15,.45]:
                    stroke([(-.43,dy-.13),(0,dy+.035),(.43,dy-.13)],.111,WHITE)
                label(0,-.51,'DOCK',.27)
            else:
                disk(0,.03,.09,WHITE)
                for r in (.23,.39,.54):
                    c.arc(0,.03,r,.2*pi,.8*pi)
                    c.set_line_width(.064)
                    color(WHITE)
                    c.stroke()
                stroke([(-.15,-.28),(0,.03),(.15,-.28)],.07,WHITE)
                label(0,-.5,'TOWER',.24)
        c.restore()
    canvas.write_to_png(str(path))
