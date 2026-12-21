"""Campus route execution against any DronePort in the ENU frame."""
import math
import time

from campus_map import HOME
from drone_port import DronePort, Flight, require
from operations import Worker, stops
import trip


class StopFlight(Exception):
    """Interruption that must not generate another route or target."""


def rounded(p):
    return tuple(round(x, 3) for x in p)


class Navigator(Flight):
    def __init__(self, port: DronePort, campus, mission, record=None):
        super().__init__(port, mission.clock, record)
        self.campus = campus
        self.mission = mission
        self.previous = None
        self.minimum = math.inf
        self.launch_point = trip.launch_pad(mission.trip['origin']) if mission.trip else HOME
        self.last_node = self.setpoint = self.launch_point
        self.target = next(k for k,p in trip.PADS.items() if p==self.launch_point)
        self.battery = None

    def observe(self, phase, state):
        truth = state.position
        self.campus.check_trace(self.previous or truth, truth)
        self.previous = truth
        self.minimum = min(self.minimum, min(box.distance(truth) for box in self.campus.boxes))
        self.battery = state.battery_pct
        m = self.mission
        if self.battery is None or self.battery < 20:
            m.command('low_battery')
        m.poll()
        m.update(phase, target=self.target, xyz=rounded(truth), speed_m_s=round(state.speed_m_s, 3),
                 battery_pct=self.battery, armed=state.armed, in_air=state.in_air, reason=m.stop_reason or m.ending,
                 min_obstacle_m=round(self.minimum, 3),
                 motor_commands=rounded(state.motor_commands) if state.motor_commands else None)

        if m.stop_reason and phase in ('takeoff', 'flying', 'paused', 'charging', 'returning','handoff'):
            raise StopFlight

    def land(self, require_home=True):
        # Only the shared simulator has a live rover position. Keep reading
        # commands while a crossing vehicle clears the descent column.
        clear = getattr(self.port, 'landing_clear', None)
        if clear and not clear():
            self.port.hold()
            deadline = self.clock.monotonic()+6
            while not clear():
                self.sample('stopping')
                if self.clock.monotonic() >= deadline:
                    self.mission.update('holding', requires_intervention=True)
                    raise RuntimeError('Landing area not clear')
                self.clock.sleep(.08)
        super().land(require_home)

    def stop_here(self):
        # Cancel the position stream before deciding whether the column is clear.
        m = self.mission
        self.port.hold()
        state = self.port.read()
        m.update('stopping', reason=m.stop_reason)
        if state.armed and state.in_air:
            deadline = self.clock.monotonic() + 4
            while self.clock.monotonic() < deadline:
                self.clock.sleep(.08)
                state = self.sample('stopping')
                if state.speed_m_s < .2:
                    break
        if state.armed:
            if state.speed_m_s >= .2 or not self.campus.descent_clear(state.position):
                m.update('holding', reason=m.stop_reason, requires_intervention=True)
                return
            self.land(require_home=False)
        m.update('stopped', reason=m.stop_reason)

    def send(self, point):
        self.port.set_target(point)
        self.setpoint = point

    def launch(self):
        self.port.takeoff()
        deadline = self.clock.monotonic() + 25
        since = None
        while self.clock.monotonic() < deadline:
            state = self.sample('takeoff')
            if (state.armed and state.in_air and state.speed_m_s < .25
                    and (state.motor_commands is None or min(state.motor_commands) > 0)
                    and math.dist(state.position, self.launch_point) < .45):
                if since is None:
                    self.send(self.launch_point)
                    since = self.clock.monotonic()
                if self.clock.monotonic() - since >= 1.5:
                    self.port.start_tracking()
                    return
            else:
                since = None
            self.clock.sleep(.08)
        raise RuntimeError('Takeoff did not stabilize')

    def goto(self, point, final):
        """Ramp along one checked segment. Pausing freezes the streamed position."""
        start = self.setpoint
        require(self.campus.clear(start, point), f'Blocked segment {start} -> {point}')
        duration = max(math.dist(start, point)/1.2, abs(start[2]-point[2])/.65, .01)
        elapsed = 0.
        last, stable = self.clock.monotonic(), None
        m = self.mission
        while elapsed < duration + 12:
            stamp = self.clock.monotonic()
            dt, last = min(.15, stamp-last), stamp
            phase = 'returning' if m.returning else ('paused' if m.paused else 'flying')
            state = self.sample(phase)
            require(state.armed and state.in_air and
                    (state.motor_commands is None or min(state.motor_commands) > 0),
                    'Lost airborne state')
            require(state.tracking, 'Position tracking stopped')
            if not m.returning and m.ending:
                return False
            if not m.returning and m.paused:
                stable = None
                self.clock.sleep(.08)
                continue
            elapsed += dt
            u = min(elapsed/duration, 1.)
            self.send(point if u == 1 else tuple(a+(b-a)*u for a,b in zip(start, point)))
            if (u == 1 and math.dist(state.position, point) < .32 and math.dist(state.xyz, point) < .18
                    and state.speed_m_s < .23):
                stable = stable or stamp
                if stamp-stable >= (1.5 if final else .45):
                    self.last_node = point
                    m.log(f'{self.target}   actual={rounded(state.position)}   target={point}')
                    return True
            else:
                stable = None
            self.clock.sleep(.08)
        raise RuntimeError(f'Waypoint timeout at {point}')

    def follow(self, name, route):
        self.target = name
        for i, point in enumerate(route[1:], 1):
            self.mission.status['waypoint'] = [i, len(route)-1]
            if not self.goto(point, i == len(route)-1):
                return False
        m = self.mission
        if name!='BASE' and m.operation.charging and not m.trip:
            # A simulated service dwell only. Never change PX4 telemetry or stop tracking.
            for _ in range(25):
                state = self.sample('charging')
                require(state.armed and state.in_air and state.tracking
                        and math.dist(state.position,route[-1])<.4,'Lost charger waypoint')
                if m.ending:
                    return False
                self.clock.sleep(.08)
        if name!='BASE' and (m.ending or m.stop_reason):
            return False
        if not (m.trip and m.operation.charging):
            m.operation.arrive(name,self.previous)
        m.status['visited'].append(name)
        return True

    def return_home(self, planned):
        self.mission.returning = True
        self.mission.paused = False
        # Cancellation midway: first retrace the partial edge to its known-clear
        # grid node. A direct shortcut to BASE could pass through a building.
        if self.mission.ending:
            planned = [self.setpoint, self.last_node]
            if self.last_node != HOME:
                planned.extend(self.campus.route(self.last_node, HOME)[1:])
            self.mission.log(f'Return requested ({self.mission.ending}): {planned}')
        self.mission.status['return_path'] = planned
        self.follow('BASE', planned)

    def handoff(self):
        """Remain under the same offboard controller until a checked next leg arrives."""
        m = self.mission
        until = time.monotonic()+1.5
        m.status['handoff_until'] = until
        while time.monotonic()<until:
            s = self.sample('handoff')
            require(s.armed and s.in_air and s.tracking and
                    math.dist(s.position,self.setpoint)<.45,'Lost handoff position')
            if m.ending:
                return False
            if m.next_trip:
                uid,options,config = m.next_trip
                m.next_trip = None
                names = stops(config[1],config[2])
                plan,_ = trip.flight(self.campus,names,options['origin'],options['home'],options['via'])
                require(plan[0][1][0]==self.last_node,'Unexpected handoff origin')
                m.status.setdefault('previous_tasks',[]).append(m.status['task_id'])
                m.trip,m.plan = options,plan
                m.operation = Worker(m.backend,m.status,config)
                m.started = self.clock.monotonic()
                m.update('flying',task_id=uid,visited=[],route=plan,targets=[n for n,_ in plan],
                         target=plan[0][0],handoff_until=None)
                return True
            self.send(self.setpoint)
            self.clock.sleep(.06)
        return False

    def station_visits(self):
        m = self.mission
        while True:
            for index,(name,route) in enumerate(m.plan):
                m.operation.debit(index)
                if name=='BASE':
                    self.return_home(route)
                    return HOME
                if not self.follow(name,route):
                    break
            if not m.ending and not m.operation.charging and self.handoff():
                continue
            if not m.ending:
                pad = trip.PADS[self.target]
                for point in self.campus.route(self.last_node,pad)[1:] if self.last_node!=pad else ():
                    if not self.goto(point,True):
                        break
                if not m.ending:
                    require(self.campus.descent_clear(self.previous),'Blocked landing column')
                    return pad
            self.return_home(None)
            return HOME

    def charge_parked(self):
        m = self.mission
        for _ in range(25):
            s = self.sample('charging')
            require(not s.armed and not s.in_air,'Charging requires parked aircraft')
            if m.ending:
                return
            self.clock.sleep(.08)
        m.operation.arrive('CHARGER',self.previous)

    def run(self):
        m = self.mission
        self.preflight(HOME[2],self.launch_point[:2])
        require(self.battery is not None and self.battery >= 25, 'Battery unavailable or below 25%')
        m.poll()
        if m.stop_reason:
            m.update('stopped', reason=m.stop_reason)
            return
        if m.ending:
            m.update('cancelled', reason=m.ending)
            return
        m.started = self.clock.monotonic()
        destination = HOME
        parked = (m.trip and len(m.plan)==1 and m.plan[0][0] in ('BASE','CHARGER')
                  and self.launch_point==trip.PADS[m.plan[0][0]])
        try:
            if parked:
                destination = self.launch_point
                m.status['visited'].append(m.plan[0][0])
            else:
                self.port.arm()
                self.launch()
                if m.trip:
                    destination = self.station_visits()
                else:
                    for index,(name, route) in enumerate(m.plan[:-1]):
                        m.operation.debit(index)
                        if not self.follow(name, route):
                            break
                    m.operation.debit(-1)
                    self.return_home(m.plan[-1][1])
                self.land(require_home=destination==HOME)
            if m.trip and m.operation.charging and not m.ending and not m.stop_reason:
                self.charge_parked()
        except StopFlight:
            self.stop_here()
            return
        except BaseException:
            # Do not blindly descend onto a roof on a telemetry or tracking error.
            self.port.hold()
            current = self.port.read()
            if current.armed and self.campus.descent_clear(current.position):
                self.land(require_home=False)
            raise
        if m.stop_reason:
            m.update('stopped', reason=m.stop_reason)
            return
        state = {None:'completed', 'cancel':'cancelled', 'return':'returned',
                 'timeout':'timed_out', 'low_battery':'low_battery'}[m.ending]
        error = math.dist(self.previous,(*destination[:2],0))
        require(error < .35,'Landed outside destination tolerance')
        m.update(state, landing_error_m=round(error,3))
