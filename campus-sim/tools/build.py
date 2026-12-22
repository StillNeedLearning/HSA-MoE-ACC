"""Rebuild local meshes from the campus collisions and generate surface artwork."""
from random import Random
import xml.etree.ElementTree as ET

import surface
from mesh import Mesh, materials
from layout import WORLD, GROUND_SIZE

ASSETS = WORLD.parent / 'assets'
WHITE, WALL, STEEL, DARK = 'f6f3e6', 'dedbc7', '788f97', '263b49'
GLASS, BLUE, AQUA = '30607a', '3865a4', '259e9c'
YELLOW, ORANGE, RED, VIOLET = 'ffbe36', 'e67829', 'd84839', '605591'
ACCENTS = dict(ZONE_A=BLUE, ZONE_B=ORANGE, ZONE_C=VIOLET, MEDBAY=RED,
               EAST_BUILDING=AQUA, NORTHWEST_STORAGE='517588', SOUTH_SERVICE_BLOCK=ORANGE)


def numbers(s):
    return tuple(map(float, s.split()))


def solid(link, name, mesh, colour):
    c = link.find(f"collision[@name='{name}_collision']")
    x,y,z = numbers(c.findtext('pose'))[:3]
    shape = c.find('geometry')
    if shape.find('box') is not None:
        w,d,h = numbers(shape.findtext('box/size'))
        mesh.box(colour,x,y,z,w,d,h)
        return x,y,z,w,d,h
    r = float(shape.findtext('cylinder/radius'))
    h = float(shape.findtext('cylinder/length'))
    mesh.taper(colour,x,y,z-h/2,r,r,h,24)


def solar(m,x,y,z,nx,ny):
    w,d = nx*.49, ny*.56
    m.box(STEEL,x,y,z+.044,w+.06,d+.06,.088)
    for i in range(nx):
        for j in range(ny):
            a,b = x+(i-(nx-1)/2)*.49, y+(j-(ny-1)/2)*.56
            m.box('203a61',a,b,z+.1,.465,.535,.026)
            m.box('46739a',a,b,z+.116,.018,.535,.008)


def fan(m,x,y,z):
    m.box(STEEL,x,y,z+.1,.57,.57,.2)
    m.box(WHITE,x,y,z+.21,.61,.61,.04)
    m.taper(DARK,x,y,z+.23,.255,.255,.025,16)
    for i in range(-2,3):
        m.box(STEEL,x+i*.084,y,z+.26,.021,.46-abs(i)*.052,.015)


def building(n, link, m):
    accent = ACCENTS[n]
    main = dict(ZONE_A='building', ZONE_B='booth', ZONE_C='warehouse', MEDBAY='clinic')
    x,y,_,w,d,h = solid(link, main.get(n,'structure'), m, WALL)
    if link.find("collision[@name='roof_collision']") is not None:
        _,_,z,_,_,th = solid(link,'roof',m,accent)
        top = z+th/2
    else:
        top = h
    # Plinth, eaves, roof membrane and inset glass on all four elevations.
    m.box(STEEL,x,y,.115,w+.032,d+.032,.23)
    m.box(accent,x,y,h-.12,w+.054,d+.054,.21)
    m.box('b2c1bf',x,y,top+.015,w-.2,d-.2,.03)
    for side in (-1,1):
        for swap in (False,True):
            span,depth = (d,w) if swap else (w,d)

            def wall(col, u, z, length, height, t=.04):
                v = side*(depth/2+t/2-.002)
                if swap:
                    m.box(col,x+v,y+u,z,t,length,height)
                else:
                    m.box(col,x+u,y+v,z,length,t,height)

            dock = n in ('ZONE_C','NORTHWEST_STORAGE','SOUTH_SERVICE_BLOCK') and swap and side==1
            if dock:
                dh,dw = h*.8,span*.64
                wall(DARK,0,dh/2,dw+.11,dh+.08)
                wall(STEEL,0,dh/2,dw,dh,.056)
                for i in range(1,10):
                    wall('aec0bd',0,dh*i/10,dw,.027,.07)
                wall(YELLOW,0,dh+.055,dw+.15,.075,.08)
                continue
            for row in ([.37,.73] if h>2.1 else [.58]):
                wall(DARK,0,h*row,span-.23,.48)
                count = max(2,round(span/.55))
                pitch = (span-.25)/count
                for i in range(count):
                    wall(GLASS if i%3 else '417894',(i-(count-1)/2)*pitch,h*row,pitch-.05,.39,.046)
                wall(WHITE,0,h*row-.245,span-.16,.052,.072)
            if (not swap and side==-1) or (swap and side==-1 and n in ('ZONE_A','ZONE_B')):
                wall(WHITE,0,.58,.83,1.16,.076)
                wall(DARK,0,.54,.69,1.08,.084)
                for off in (-.156,.156):
                    wall(GLASS,off,.57,.256,.91,.092)
                wall(accent,0,1.17,.94,.085,.19)

    z = top+.03
    if n=='MEDBAY':
        m.box(WHITE,x,y,z+.022,1.82,1.82,.044)
        m.box(RED,x,y,z+.055,1.45,.45,.028)
        m.box(RED,x,y,z+.057,.45,1.45,.032)
        for a,b in [(.49,.14),(.14,.49)]:
            m.box(RED,x+w/2+.074,y,1.24,.055,a,b)
    elif n=='EAST_BUILDING':
        solar(m,x-.48,y-.64,z,6,3)
        for dy in (-1,0,1):
            fan(m,x+1.79,y+dy,z)
        m.box(WHITE,x-.46,y+1.04,z+.085,3.35,.8,.17)
        for dx in (-1.49,-.8,-.11,.58):
            m.box(GLASS,x+dx,y+1.04,z+.18,.6,.64,.04)
    elif n=='SOUTH_SERVICE_BLOCK':
        # Cooling plant.
        for dx in (-.86,.86):
            for dy in (-.86,.86):
                m.box(STEEL,x+dx,y+dy,z+.09,1.45,1.45,.18)
                m.taper('ccd6cd',x+dx,y+dy,z+.18,.66,.55,.24,20)
                m.taper(DARK,x+dx,y+dy,z+.42,.46,.46,.03,20)
                for i in range(-3,4):
                    m.box(STEEL,x+dx+i*.118,y+dy,z+.46,.033,.86-.08*abs(i),.02)
                m.taper(WHITE,x+dx,y+dy,z+.47,.12,.12,.035)
    elif n=='ZONE_C':
        for i in range(-5,6):
            m.box(WHITE,x+i*.229,y,z+.032,.062,d-.22,.064)
        m.box(VIOLET,x,y,z+.084,w-.27,.59,.06)
        m.box('a7d8de',x,y,z+.124,w-.36,.46,.022)
    elif n=='ZONE_B':
        m.box(ORANGE,x,y,z+.036,w-.27,d-.28,.075)
        fan(m,x,y,z+.08)
    else:
        solar(m,x,y,z,4,3 if n=='ZONE_A' else 4)


def equipment(n, link, m):
    if n=='BASE':
        for a,b in [(1,1),(1,-1),(-1,1),(-1,-1)]:
            m.taper(DARK,a,b,0,.062,.062,.05)
            m.taper(YELLOW,a,b,.05,.056,.04,.044)
    elif n=='TOWER':
        for part,col in [('foundation',STEEL),('mast',WHITE),('antenna_crossbar',DARK),('beacon',RED)]:
            solid(link,part,m,col)
        for i in range(5):
            m.taper(RED,0,1.55,.43+i*.9,.146,.146,.4,16)
        for dx in (-.54,.54):
            m.box(WHITE,dx,1.55,4.58,.17,.22,.89)
            m.box(RED,dx,1.55,4.84,.18,.23,.11)
        m.taper(DARK,0,1.55,3.48,.48,.48,.09,16)
    elif n=='CHARGER':
        solid(link,'charger_cabinet',m,DARK)
        m.box(WHITE,-1.55,.65,1.08,.62,.77,.08)
        m.box('42ce88',-1.55,.65,1.14,.52,.64,.048)
        m.box('42ce88',-1.258,.65,.77,.06,.42,.23)
        for i in range(3):
            m.box(WHITE,-1.21,.51+i*.14,.77,.04,.09,.16)
        for dx in [-.33,.33]:
            m.taper(DARK,-1.55+dx,.04,0,.07,.07,.45)
            m.taper(YELLOW,-1.55+dx,.04,.26,.072,.072,.13)
    elif n=='DOCK':
        solid(link,'loading_canopy',m,BLUE)
        for side in ['south','north']:
            solid(link,'canopy_post_'+side,m,DARK)
        solar(m,1.3,.18,2.45,2,4)
        m.box(YELLOW,.6,.18,2.37,.045,2.45,.103)
        for dy in [-.9,1.27]:
            m.box(STEEL,1.29,dy,2.235,1.39,.096,.15)
            m.box(YELLOW,1.9,dy,.38,.145,.145,.55)
        for j in range(3):
            for i in range(2 if j!=1 else 1):
                y,z = -.51+j*.64,.24+i*.485
                m.box('c68d53',1.37,y,z,.63,.56,.48)
                m.box('f4c487',1.37,y,z,.636,.08,.484)
    elif n=='ARM_WORKCELL':
        for part,col in [('table_top',STEEL),('leg_left',DARK),('leg_right',DARK),('arm_base',YELLOW)]:
            solid(link,part,m,col)
        m.box(YELLOW,0,-.365,.798,1.29,.014,.052)
    elif n=='pickup_crate':
        solid(link,'crate',m,'bf7540')
        m.box('fbd793',0,0,0,.065,.242,.211)
        m.box(WHITE,.092,0,.106,.085,.12,.003)


def landscaping(m):
    rng = Random(17)
    # All fences and trunks stay outside the +/-10 m planning square.
    for side in [-1,1]:
        for swap in [False,True]:
            def fence(col, u,v,z,w,d,h):
                if swap:
                    m.box(col,side*v,u,z,d,w,h)
                else:
                    m.box(col,u,side*v,z,w,d,h)
            fence(DARK,0,11.85,.115,23.8,.16,.23)
            for z in [.34,.54]:
                fence(STEEL,0,11.85,z,23.8,.074,.067)
            for i in range(-10,11):
                fence(WHITE,i*1.18,11.85,.33,.093,.095,.66)
            for i in range(-7,8):
                u = i*1.43+rng.uniform(-.14,.14)
                x,y = (side*11.25,u) if swap else (u,side*11.25)
                h = rng.uniform(1.15,2.15)
                if side==-1 and not swap:
                    h *= .74
                if i%5==0:
                    m.taper(DARK,x,y,0,.061,.038,1.74)
                    m.taper(DARK,x,y,1.74,.11,.15,.055)
                    m.taper('ffdf95',x,y,1.795,.122,.124,.17)
                    m.taper(DARK,x,y,1.965,.156,.034,.096)
                    continue
                m.taper('755039',x,y,0,.086,.055,h*.55,7)
                leaf = rng.choice(['338167','418251','729737','409558','23836d'])
                if i%3==0:
                    for j in range(3):
                        m.taper(leaf,x,y,h*(.29+.18*j),.52-.07*j,.018,h*.44,8)
                else:
                    r = rng.uniform(.44,.61)
                    m.taper(leaf,x,y,h*.32,.22,r,h*.27,9)
                    m.taper(leaf,x,y,h*.59,r,r*.78,h*.25,9)
                    m.taper(leaf,x,y,h*.84,r*.78,.1,h*.18,9)
    m.box(DARK,0,0,-.205,*GROUND_SIZE[:2],.39)


def main():
    world = ET.parse(WORLD).find('world')
    colours = set()
    for model in world.findall('model'):
        n = model.get('name')
        if n=='ground':
            continue
        link = model.find('link')
        m = Mesh()
        if n in ACCENTS:
            building(n,link,m)
        elif n=='perimeter':
            landscaping(m)
        else:
            equipment(n,link,m)
        if not m.faces:
            raise ValueError('No mesh for '+n)
        m.write(ASSETS / (n+'.obj'))
        colours.update(m.faces)
    materials(ASSETS / 'campus.mtl',colours)
    surface.generate(ASSETS / 'pavement.png')


if __name__ == '__main__':
    main()
