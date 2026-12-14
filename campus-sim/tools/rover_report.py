"""Plot measured Gazebo positions and wheel rates alongside the road graph."""
import csv
import json
import math
from pathlib import Path
import sys

import cairo
from layout import ROADS, SITES
from rover import HOME

navy, soft, grey = '132c43', 'e6edf0', '587186'
orange, teal = 'c45514', '007e79'


def report(source, dest):
    data = json.loads(source.with_suffix('.json').read_text())
    if data['backend'] != 'sitl' or data['state']!='completed':
        raise ValueError('Expected a completed Gazebo trace')
    with source.open() as f:
        rows = list(csv.DictReader(f))
    xy = [(float(r['x']),float(r['y'])) for r in rows]
    t = [float(r['time'])-float(rows[0]['time']) for r in rows]
    distance = sum(map(math.dist,xy,xy[1:]))
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24,1600,880)
    c = cairo.Context(surface)
    c.scale(1.6,1.6)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    def color(hexcode):
        c.set_source_rgb(*(v/255 for v in bytes.fromhex(hexcode)))
    def line(points,clr,width):
        c.new_path()
        color(clr)
        c.set_line_width(width)
        for p in points:
            c.line_to(*p)
        c.stroke()
    def label(x,y,txt,sz=14,clr=navy,bold=False):
        color(clr)
        c.select_font_face('Noto Sans CJK SC',cairo.FONT_SLANT_NORMAL,int(bold))
        c.set_font_size(sz)
        c.move_to(x,y)
        c.show_text(txt)
    def dot(x,y,r,clr):
        color(clr)
        c.arc(x,y,r,0,2*math.pi)
        c.fill()
    def plot(p):
        return 269+p[0]*22,306-p[1]*22
    color('ffffff')
    c.paint()
    label(36,45,'四轮差速小车   /   Gazebo 实测轨迹',23,navy,True)
    names = dict(MEDBAY='医疗站',ZONE_C='C 区',BASE='车位')
    label(36,73,'   →   '.join(['车位']+[names.get(p,p) for p in data['visited']]),15,teal,True)
    for road in ROADS:
        line(map(plot,road),soft,13)
    for site,p in SITES.items():
        x,y = plot(p)
        dot(x,y,4,grey)
        label(x-18,y-14,dict(BASE='H 坪',TOWER='通信塔',MEDBAY='医疗站',CHARGER='充电站',
                             DOCK='码头').get(site,site[-1]+' 区'),12,grey)
    line(map(plot,xy),teal,4)
    for name in data['visited']:
        p = HOME if name=='BASE' else SITES[name]
        x,y = plot(p)
        dot(x,y,7,navy)
        dot(x,y,3,'ffffff')
    label(plot(HOME)[0]-14,335,'车位',12,navy,True)
    line([(38,510),(82,510)],navy,2)
    label(89,515,'2 m',12)
    for x,name,value in [(510,'记录时长',f'{t[-1]:.1f} s'),(676,'轨迹长度',f'{distance:.2f} m'),
                         (832,'停车偏差',f"{100*data['parking_error_m']:.1f} cm")]:
        label(x,132,name,14,grey)
        label(x,169,value,24,navy,True)
    label(510,228,'左右侧轮速均值  (rad/s)',16,navy,True)
    for x,clr,txt in [(823,teal,'左侧'),(903,orange,'右侧')]:
        line([(x,223),(x+15,223)],clr,3)
        label(x+20,228,txt,13,clr)
    for value in (-4,0,4,8):
        y = 388-16*value
        line([(539,y),(962,y)],soft if value else grey,1)
        label(510,y+4,str(value),12,grey)
    def tx(seconds):
        return 539+seconds/t[-1]*423
    for sec in range(0,int(t[-1])+1,10):
        label(tx(sec)-5,477,str(sec),12,grey)
    for a,b,clr in [('fl','rl',teal),('fr','rr',orange)]:
        c.set_dash([] if a=='fl' else [4,3])
        line([(tx(time),388-8*(float(r[a])+float(r[b]))) for time,r in zip(t,rows)],clr,1.8)
    label(510,515,'横轴为时间（秒）    ·    两侧轮速方向相反时，小车原地转向',13,grey)
    surface.write_to_png(str(dest))


if __name__=='__main__':
    report(Path(sys.argv[1]),Path(sys.argv[2]))
