"""Gazebo Harmonic adapter. Only local campus topics, no physical drivers."""
import os
import time
from math import atan2, isfinite

from gz.msgs10.model_pb2 import Model
from gz.msgs10.odometry_pb2 import Odometry
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.msgs10.twist_pb2 import Twist
from gz.transport13 import Node

from rover import Sample, MAX_V, MAX_W

now = time.monotonic
MODEL = 'rover_01'
PREFIX = '/model/'+MODEL
WHEELS = ('front_left_wheel','rear_left_wheel','front_right_wheel','rear_right_wheel')


class GazeboPort:
    def __init__(self):
        os.environ.update(GZ_IP='127.0.0.1', GZ_PARTITION=f'hsa_x500_{os.getuid()}')
        self.pose = self.odom = self.joints = self.air = None
        self.node = Node()
        self.node.subscribe(Pose_V,'/world/campus/pose/info', self.on_pose)
        self.node.subscribe(Odometry,PREFIX+'/odometry', self.on_odom)
        self.node.subscribe(Model,PREFIX+'/joints', self.on_joints)
        self.pub = self.node.advertise(PREFIX+'/cmd_vel', Twist)

    def on_pose(self, msg):
        for item in msg.pose:
            if item.name == MODEL:
                p,q = item.position,item.orientation
                yaw = atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
                self.pose = now(),(p.x,p.y),yaw
            elif item.name == 'x500_0':
                p = item.position
                self.air = now(),(p.x,p.y,p.z)

    def aircraft(self):
        reading = self.air
        return reading[1] if reading and now()-reading[0] < .4 else None

    def on_odom(self, msg):
        self.odom = now(), msg.twist.linear.x, msg.twist.angular.z

    def on_joints(self, msg):
        speeds = {j.name:j.axis1.velocity for j in msg.joint}
        if all(n in speeds for n in WHEELS):
            self.joints = now(), tuple(speeds[n] for n in WHEELS)

    def ready(self):
        return all((self.pose, self.odom, self.joints)) and self.pub.has_connections()

    def sample(self):
        pose,odom,joints = self.pose,self.odom,self.joints
        if not self.ready() or now()-min(pose[0],odom[0],joints[0]) > .4:
            raise RuntimeError('Stale or missing rover telemetry')
        return Sample(pose[1],pose[2],odom[1],odom[2],joints[1]).validate()

    def velocity(self,v,w):
        if not isfinite(v+w) or abs(v)>MAX_V or abs(w)>MAX_W:
            raise ValueError('Invalid speed command')
        msg = Twist()
        msg.linear.x, msg.angular.z = v,w
        self.pub.publish(msg)


if __name__ == '__main__':
    port = GazeboPort()
    for _ in range(100):
        if port.ready():
            print(port.sample())
            break
        time.sleep(.04)
    else:
        raise SystemExit(f'No complete feedback: {port.pose} {port.odom} {port.joints}')
