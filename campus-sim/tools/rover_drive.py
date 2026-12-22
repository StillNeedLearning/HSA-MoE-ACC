"""Independent drive worker. Poll the MCP supervisor even while braking or connecting."""
import argparse
import csv
import fcntl
import json
from math import dist
import os
from pathlib import Path
import signal
import time
from uuid import uuid4

from mcp_flight import Supervisor
from rover import DryPort, EDGES, HOME, PAD, TOL, pad_occupied, plan, route, steering
from operations import Worker, runtime_dir
import trip
from device_id import ROVER, DRONE, validate_id

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT/'.runtime'
now = time.monotonic


def parking(backend, agent_id, home_xy):
    if agent_id == ROVER:
        if home_xy is not None:
            raise ValueError('The built-in rover has a fixed garage')
        return HOME
    if backend != 'dry-run' or agent_id == DRONE:
        raise ValueError('Additional rovers require a distinct offline instance')
    home = tuple(home_xy or ())
    if home in (HOME,PAD) or home not in {p for edge in EDGES for p in edge}:
        raise ValueError('Expected an alternate ground road node')
    return home


def status_path(backend, agent_id=ROVER):
    if backend not in ('dry-run','sitl'):
        raise ValueError('Expected simulation backend')
    if validate_id(agent_id) != ROVER:
        if backend != 'dry-run' or agent_id == DRONE:
            raise ValueError('Invalid rover instance')
        return runtime_dir(backend)/f'rover-instance-{agent_id}-{backend}.json'
    return runtime_dir(backend)/f'rover-{backend}.json'


class Drive:
    def __init__(self, backend, task, timeout, agent_id=ROVER, home_xy=None):
        self.path = status_path(backend, agent_id)
        self.home = parking(backend, agent_id, home_xy)
        self.dry = backend == 'dry-run'
        self.task = task or uuid4().hex
        self.link = Supervisor(task,backend) if task else None
        self.status = dict(agent_id=agent_id,task_id=self.task,backend=backend,visited=[],state='queued')
        self.operation = Worker(backend,self.status)
        self.trip = json.loads(os.environ.pop('HSA_TRIP','null'))
        self.destination = self.home
        self.request_home = self.returned = False
        self.deadline = now()+timeout
        self.last = 0
        self.stop = None
        self.port = None
        self.history = runtime_dir(backend)/'logs'/f'rover-{backend}-{self.task}.csv'

    def command(self, cmd):
        if cmd=='return':
            if self.status.get('target')!='BASE':
                self.request_home = True
            return
        self.stop = self.stop or cmd

    def poll(self):
        if self.link:
            self.link.poll(self)
        if now() >= self.deadline:
            self.command('timeout')
        if not self.dry:
            time.sleep(.025)
        return not self.stop and not self.request_home

    def update(self, phase, sample=None, **values):
        changed = phase != self.status['state']
        self.status.update(state=phase, updated=time.time(), **values)
        if sample:
            self.status.update(xyz=[*sample.xy,0.], yaw_rad=sample.yaw, speed_m_s=abs(sample.v),
                               angular_rad_s=sample.w, wheel_rad_s=sample.wheels)
            self.csv.writerow([self.status['updated'],phase,*sample.xy,sample.yaw,sample.v,sample.w,
                               *(sample.wheels or ('',)*4)])
        # DryPort advances 80 ms of motion every ~6 ms of wall time. Publish
        # turns often enough that the monitor does not join distant waypoints.
        if changed or now()-self.last > (.025 if self.dry else .12):
            data = json.dumps(self.status, allow_nan=False, indent=2)+'\n'
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(data)
            tmp.replace(self.path)
            self.last = now()
            if changed and not self.link:
                print(phase, self.status.get('target'), self.status.get('xyz'), flush=True)

    def brake(self):
        end, settled = now()+2., None
        while now() < end:
            self.port.velocity(0.,0.)
            if not self.dry:
                time.sleep(.03)
            try:
                s = self.port.sample()
            except RuntimeError:
                settled = None
                continue
            if s.stopped():
                settled = settled or now()
                if self.dry or now()-settled >= .14:
                    return s
            else:
                settled = None
        raise RuntimeError('Could not confirm wheel stop')

    def follow(self, sites):
        if self.dry:
            self.port = DryPort(tuple(self.trip['origin']) if self.trip else self.home)
        else:
            from rover_gz import GazeboPort
            self.port = GazeboPort()
            end = now()+6
            while not self.port.ready():
                if not self.poll():
                    return
                if now() > end:
                    raise RuntimeError('No campus rover feedback. Start ./run-x500')
        start = self.port.sample()
        if not start.stopped():
            raise RuntimeError('Rover already moving')
        if self.trip:
            if dist(self.trip['origin'],start.xy)>.15:
                raise RuntimeError('Rover moved after planning')
            legs = trip.ground(sites,start.xy,self.home,self.trip['home'],self.trip.get('avoid_pad',False))
        else:
            legs = plan(sites,start.xy,home=self.home)
        self.destination = legs[-1][1][-1]
        self.status['route'] = legs
        self.walk(legs)
        if self.request_home and not self.stop:
            self.request_home = False
            self.returned = True
            self.destination = self.home
            s = self.brake()
            self.walk([('BASE',route(s.xy,self.home))])

    def avoid_aircraft(self):
        if self.dry:
            return False
        # The mission file is atomically published. Actual altitude comes from
        # Gazebo, so a finished flight never keeps an empty intersection closed.
        try:
            m = json.loads((RUNTIME/'mission.json').read_text())
            descending = (time.time()-m['updated'] < 1 and
                          m['state'] in ('returning','landing','stopping'))
        except (OSError,ValueError,KeyError):
            descending = False
        return pad_occupied(self.port.aircraft(), descending)

    def walk(self,legs):
        for index,(name,points) in enumerate(legs):
            self.operation.debit(-1 if name=='BASE' else index)
            phase = 'returning' if name=='BASE' else 'driving'
            self.status['target'] = name
            i = 1
            while i < len(points):
                # Decide at the entrance, not at dispatch. The aircraft may
                # already have taken off or landed during the preceding leg.
                if points[i] == PAD and self.avoid_aircraft():
                    points[i:] = route(points[i-1],points[-1],occupied=True)[1:]
                point = points[i]
                while self.poll():
                    s = self.port.sample()
                    self.update(phase,s,waypoint=[i,len(points)-1])
                    if dist(s.xy,point) <= TOL:
                        break
                    if not self.dry:
                        air = self.port.aircraft()
                        if air and air[2]<.7 and dist(s.xy,air[:2])<.72:
                            raise RuntimeError('Aircraft on roadway')
                    self.port.velocity(*steering(s,point))
                if self.stop or self.request_home:
                    return
                i += 1
            s = self.brake()
            if dist(s.xy,points[-1]) > .11:
                raise RuntimeError('Missed stop')
            if not self.poll():
                return
            if name!='BASE' and self.operation.charging:
                self.update('charging',s)
                until = now()+1.5
                while now()<until:
                    if not self.poll():
                        return
                    s = self.port.sample()
                    if not s.stopped() or dist(s.xy,points[-1])>.11:
                        raise RuntimeError('Left charger waypoint')
                    self.update('charging',s)
            self.operation.arrive(name,(*s.xy,0.))
            self.status['visited'].append(name)
            self.update('arrived',s)
            if not self.poll():
                return

    def run(self, sites):
        if not self.trip:
            plan(sites,self.home,home=self.home)
        self.history.parent.mkdir(parents=True,exist_ok=True)
        with self.path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.history.open('x') as log:
                self.csv = csv.writer(log)
                self.csv.writerow('time,phase,x,y,yaw,v,w,fl,rl,fr,rr'.split(','))
                self.update('connecting',trace=str(self.history))
                final, s = 'completed', None
                try:
                    self.follow(sites)
                    if self.returned:
                        final = 'returned'
                    if self.stop:
                        final = {'timeout':'timed_out','cancel':'cancelled'}.get(self.stop,'stopped')
                except Exception as exc:
                    final,self.stop = 'failed',str(exc)
                finally:
                    if self.port:
                        try:
                            s = self.brake()
                        except Exception as exc:
                            final,self.stop = 'failed',f'{self.stop or ""} {exc}'.strip()
                            self.status['requires_intervention'] = True
                    if final in ('completed','returned') and (s is None or dist(s.xy,self.destination)>.11):
                        final,self.stop = 'failed','Parking not confirmed'
                    self.update(final,s,reason=self.stop,stopped=bool(s and s.stopped()),
                                parking_error_m=round(dist(s.xy,self.destination),4) if s and final in ('completed','returned') else None)
                    self.history.with_suffix('.json').write_text(self.path.read_text())
                return self.status


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backend',choices=('dry-run','sitl'),default='dry-run')
    p.add_argument('--agent-id',default=ROVER)
    p.add_argument('--home-xy',type=float,nargs=2)
    p.add_argument('--task')
    p.add_argument('--timeout',type=int,default=240)
    p.add_argument('sites',nargs='+')
    args = p.parse_args()
    job = Drive(args.backend,args.task,args.timeout,args.agent_id,args.home_xy)
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_: job.command('emergency_stop'))
    status = job.run(args.sites)
    if not args.task:
        print('visited',status['visited'],'parking error (m)',status['parking_error_m'],status['reason'])
    if status['state'] == 'failed':
        raise SystemExit(1)
