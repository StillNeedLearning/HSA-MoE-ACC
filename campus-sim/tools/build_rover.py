"""Build the campus four-wheel skid-steer body, using Gazebo's DiffDrive system."""
from pathlib import Path
from xml.etree import ElementTree as ET

OUT = Path(__file__).resolve().parents[1] / 'worlds/rover/model.sdf'
BLACK = '.045 .055 .068'
GREY = '.19 .24 .29'
ORANGE = '1 .32 .028'
IVORY = '.9 .93 .9'


def add(parent, tag, text=None, **attrs):
    node = ET.SubElement(parent, tag, **attrs)
    if text is not None:
        node.text = str(text)
    return node


def body(model, name, pose, mass, moments):
    link = add(model, 'link', name=name)
    add(link, 'pose', pose)
    inertia = add(link, 'inertial')
    add(inertia, 'mass', mass)
    tensor = add(inertia, 'inertia')
    for key, val in zip(('ixx','iyy','izz','ixy','ixz','iyz'), (*moments,0,0,0)):
        add(tensor, key, val)
    return link


def shape(link, name, pose, size, color=None):
    part = add(link, 'visual' if color else 'collision', name=name)
    add(part, 'pose', pose)
    geo = add(part, 'geometry')
    if isinstance(size, str):
        add(add(geo,'box'),'size',size)
    elif len(size) == 2:
        cyl = add(geo, 'cylinder')
        add(cyl, 'radius', size[0])
        add(cyl, 'length', size[1])
    else:
        add(add(geo,'sphere'), 'radius', size[0])
    if color:
        mat = add(part,'material')
        for key in ('ambient','diffuse'):
            add(mat, key, color+' 1')
    return part


def build():
    root = ET.Element('sdf', version='1.9')
    model = add(root, 'model', name='rover_01')
    chassis = body(model,'chassis','0 0 .159 0 0 0',4.8,(.039,.102,.114))
    shape(chassis,'bumper','0 0 .025 0 0 0','.55 .32 .224')
    shape(chassis,'base','0 0 0 0 0 0','.51 .30 .13',GREY)
    shape(chassis,'shell','0 0 .063 0 0 0','.53 .32 .076',ORANGE)
    shape(chassis,'tray','-.045 0 .106 0 0 0','.39 .275 .012',BLACK)
    for i in range(6):
        shape(chassis,'slat'+str(i),f'{-.205+i*.064} 0 .115 0 0 0','.028 .25 .009',GREY)
    for sign in (-1,1):
        shape(chassis,'rail'+str(sign),f'-.046 {sign*.139} .123 0 0 0','.396 .014 .044',ORANGE)
        shape(chassis,'guard'+str(sign),f'{sign*.265} 0 -.018 0 0 0','.022 .314 .052',BLACK)
        shape(chassis,'head'+str(sign),f'.268 {sign*.108} .062 0 0 0','.009 .069 .028',IVORY)
        shape(chassis,'tail'+str(sign),f'-.268 {sign*.108} .062 0 0 0','.009 .069 .028','.92 .04 .03')
    shape(chassis,'visor','.207 0 .113 0 0 0','.074 .24 .04',BLACK)
    shape(chassis,'stripe','.208 0 .134 0 0 0','.046 .185 .004',IVORY)
    wheels = []
    for side, s in [('left',1),('right',-1)]:
        for axle, x in [('front',.14),('rear',-.14)]:
            name = axle+'_'+side
            link = body(model,name,f'{x} {s*.205} .103 -1.57079632679 0 0',.38,(.0012,.0012,.0019))
            shape(link,'tire','0 0 0 0 0 0',(.102,.081),BLACK)
            shape(link,'rim',f'0 0 {s*.042} 0 0 0',(.066,.009),GREY)
            shape(link,'hub',f'0 0 {s*.05} 0 0 0',(.033,.012),ORANGE)
            shape(link,'index',f'.044 0 {s*.048} 0 0 0','.033 .009 .003',IVORY)
            # Spherical contacts and lateral slip as in Gazebo's diff_drive_skid example.
            col = shape(link,'contact','0 0 0 0 0 0',(.102,))
            ode = add(add(add(col,'surface'),'friction'),'ode')
            for k,v in [('mu',.65),('mu2',1),('slip1',.035),('slip2',0),('fdir1','0 0 1')]:
                add(ode,k,v)
            joint = add(model,'joint',name=name+'_wheel',type='revolute')
            add(joint,'parent','chassis')
            add(joint,'child',name)
            add(add(joint,'axis'),'xyz','0 0 1')
            wheels.append((side+'_joint',name+'_wheel'))
    drive = add(model,'plugin',filename='gz-sim-diff-drive-system',name='gz::sim::systems::DiffDrive')
    for k,v in wheels + [('wheel_separation',.41),('wheel_radius',.102),('odom_publish_frequency',40),
                         ('max_linear_velocity',.8),('min_linear_velocity',-.8),
                         ('max_angular_velocity',1.65),('min_angular_velocity',-1.65),
                         ('max_linear_acceleration',1.8),('min_linear_acceleration',-2.4)]:
        add(drive,k,v)
    pub = add(model,'plugin',filename='gz-sim-joint-state-publisher-system',
              name='gz::sim::systems::JointStatePublisher')
    add(pub,'topic','/model/rover_01/joints')
    ET.indent(root)
    ET.ElementTree(root).write(OUT, encoding='utf-8', xml_declaration=True)


if __name__ == '__main__':
    build()
