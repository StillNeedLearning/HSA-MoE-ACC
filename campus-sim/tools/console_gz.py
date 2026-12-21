"""Passive local Gazebo telemetry. No MAVLink, command publisher or motor control."""
import math
import os
import sys
import time

sys.path.append('/usr/lib/python3/dist-packages')
from gz.msgs10.actuators_pb2 import Actuators
from gz.msgs10.model_pb2 import Model
from gz.msgs10.odometry_pb2 import Odometry
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.transport13 import Node

from rover_gz import PREFIX, WHEELS

CLOCK = time.monotonic
AIR, GROUND = 'drone-01', 'rover-01'


class Monitor:
    def __init__(self):
        os.environ.update(GZ_IP='127.0.0.1',GZ_PARTITION=f'hsa_x500_{os.getuid()}')
        self.poses, self.motors, self.velocity = {}, {}, {}
        self.air_speed_origin = None
        self.node = Node()
        self.node.subscribe(Pose_V,'/world/campus/pose/info', self.pose)
        self.node.subscribe(Actuators,'/x500_0/command/motor_speed', self.air)
        self.node.subscribe(Model,PREFIX+'/joints', self.ground)
        self.node.subscribe(Odometry,PREFIX+'/odometry', self.speed)

    def pose(self,msg):
        t = CLOCK()
        for item in msg.pose:
            if item.name not in ('x500_0','rover_01'):
                continue
            device = AIR if item.name=='x500_0' else GROUND
            p = item.position
            point = (p.x,p.y,max(0.,p.z))
            if not all(map(math.isfinite,point)):
                continue
            # The traffic guard polls independently. Dropping poses here can
            # make two updates look like one large velocity spike.
            self.poses[device] = (t,point)
            if device == AIR:
                if self.air_speed_origin is not None:
                    last,prev = self.air_speed_origin
                    dt = t-last
                    if dt < .08:
                        continue
                    if dt < .6:
                        self.velocity[AIR] = (t,math.dist(point,prev)/dt)
                self.air_speed_origin = (t,point)

    def air(self,msg):
        self.motors[AIR] = (CLOCK(),list(msg.velocity))

    def ground(self,msg):
        values = {j.name:j.axis1.velocity for j in msg.joint}
        if all(k in values for k in WHEELS):
            self.motors[GROUND] = (CLOCK(),[values[k] for k in WHEELS])

    def speed(self,msg):
        self.velocity[GROUND] = (CLOCK(),abs(msg.twist.linear.x))

    def sample(self,device):
        now = CLOCK()
        def fresh(source):
            t,v = source.get(device,(0,None))
            return v if now-t<1 else None
        pos,motors,speed = fresh(self.poses),fresh(self.motors),fresh(self.velocity)
        if pos is None or motors is None or len(motors)!=4 or not all(map(math.isfinite,motors)):
            return None
        return dict(position=[round(v,3) for v in pos], channels=[round(v,2) for v in motors],
                    speed=round(speed,2) if speed is not None and math.isfinite(speed) else None)
