"""Render a synchronized speed chart from a completed local fleet evaluation."""
import csv
import json
import math
from pathlib import Path
import sys

import cairo
from parallel import moving_intervals


def report(source, output):
    case = next(c for c in json.loads(source.read_text())['cases'] if c.get('tool')=='parallel' and 'sitl' in c)
    actual = case['sitl']
    def load(action):
        with (source.parent / Path(actual['traces'][action]).name).open() as stream:
            return list(csv.DictReader(stream))
    air,car = load('fly'),load('drive')
    start = min(float(rows[0]['time']) for rows in (air,car))
    duration = max(float(rows[-1]['time']) for rows in (air,car))-start
    stop = 5*math.ceil(duration/5)
    spans = list(moving_intervals(air,car))
    assert round(sum(b-a for a,b in spans),3)==actual['moving_overlap_s']
    img = cairo.ImageSurface(cairo.FORMAT_RGB24,1800,920)
    c = cairo.Context(img)
    c.scale(2,2)
    ink,muted,teal,blue = '112e45','52697b','05756d','235bc2'
    def color(code):
        c.set_source_rgb(*(v/255 for v in bytes.fromhex(code)))
    def rect(x,y,w,h,clr):
        color(clr)
        c.new_path()
        c.rectangle(x,y,w,h)
        c.fill()
    def text(x,y,t,size=13,clr=ink,bold=False):
        color(clr)
        c.select_font_face('Noto Sans CJK SC',cairo.FONT_SLANT_NORMAL,int(bold))
        c.set_font_size(size)
        c.move_to(x,y)
        c.show_text(t)
    def x(t):
        return 116+(t-start)*745/stop
    rect(0,0,900,460,'ffffff')
    text(32,40,'Gazebo   /   一车一机并行测试',22,ink,True)
    text(32,70,case['instruction'],15,muted)
    text(664,42,'同时运动',15,muted)
    text(740,44,f"{actual['moving_overlap_s']:.2f} 秒",24,teal,True)
    rect(116,101,745,270,'f5f8fa')
    c.set_antialias(cairo.ANTIALIAS_NONE)
    for a,b in spans:
        rect(x(a),101,x(b)-x(a),270,'c9eee1')
    c.set_antialias(cairo.ANTIALIAS_DEFAULT)
    for tick in range(0,stop+1,5):
        pos=x(start+tick)
        rect(pos,101,.65,270,'cad6dc')
        text(pos-6,394,str(tick),12,muted)
    for rows,base,col,clr,name in [(car,222,'v',teal,'小车'),(air,369,'speed_m_s',blue,'无人机')]:
        vmax=max(1,math.ceil(2*max(abs(float(r[col])) for r in rows))/2)
        text(30,base-65,name,16,clr,True)
        text(30,base-43,'m/s',12,muted)
        for v in (0,vmax/2,vmax):
            y = base-106*v/vmax
            rect(116,y,745,.75,'bfced5')
            text(81,y+4,f'{v:g}',11,muted)
        c.new_path()
        for row in rows:
            c.line_to(x(float(row['time'])),base-106*abs(float(row[col]))/vmax)
        color(clr)
        c.set_line_join(cairo.LINE_JOIN_ROUND)
        c.set_line_width(2)
        c.stroke()
    rect(32,422,15,13,'c9eee1')
    text(56,434,'绿色区域内小车在行驶、无人机在空中，两者速度均超过 0.15 m/s。',13,muted)
    text(708,434,'任务开始后的时间（秒）',13,muted)
    img.write_to_png(str(output))


if __name__=='__main__':
    report(Path(sys.argv[1]),Path(sys.argv[2]))
