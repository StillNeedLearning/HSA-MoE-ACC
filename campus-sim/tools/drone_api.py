"""Public Python entry point for campus drone tasks and supervision."""
from contextlib import contextmanager, nullcontext
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import threading
import time

from campus_map import Campus, WORLD
from operations import Worker, runtime_dir
from drone_port import trace_file
from x500_nav import Navigator

RUNTIME = WORLD.parents[1] / '.runtime'
STATUS = RUNTIME / 'mission.json'
COMMANDS = ('pause', 'resume', 'return', 'cancel', 'emergency_stop')
BACKENDS = ('sitl', 'dry-run')


def status_path(backend):
    if backend not in BACKENDS:
        raise ValueError(f'Unsupported flight backend: {backend}')
    return STATUS if backend == 'sitl' else runtime_dir(backend) / 'dry-run.json'


class Mission:
    def __init__(self, plan, timeout, *, backend='sitl', clock=time, log=None, supervisor=None):
        if type(timeout) is not int or not 1 <= timeout <= 1800:
            raise ValueError('Timeout must be between 1 and 1800 seconds')
        self.clock = clock
        self.log = log or (lambda message: None)
        self.backend = backend
        self.status_path = status_path(backend)
        self.plan = plan
        self.timeout = timeout
        self.paused = False
        self.ending = None
        self.started = None
        self.returning = False
        self.sock = None
        self.publishing = False
        self.status = dict(state='connecting', backend=backend, targets=[name for name,_ in plan],
                           visited=[], route=plan, pid=os.getpid())
        self.operation = Worker(backend,self.status)
        self.last_write = 0
        self.supervisor = supervisor
        self.stop_reason = None
        self.trip = self.next_trip = None
        if supervisor:
            self.status['task_id'] = supervisor.task_id

    def update(self, state, **values):
        changed = state != self.status['state'] or self.last_write == 0
        self.status.update(state=state, updated=time.time(), **values)
        if not self.publishing:
            return
        if changed or time.monotonic() - self.last_write > .25:
            temp = self.status_path.with_suffix('.tmp')
            payload = json.dumps(self.status, allow_nan=False, ensure_ascii=False, indent=2) + '\n'
            temp.write_text(payload)
            temp.replace(self.status_path)
            if 'trace' in self.status and state in (
                    'completed', 'returned', 'cancelled', 'failed', 'low_battery', 'timed_out', 'stopped', 'holding'):
                Path(self.status['trace']).with_suffix('.json').write_text(payload)
            self.last_write = time.monotonic()

    def command(self, cmd):
        # A stop overrides even a return or an earlier cancellation.
        if cmd in ('emergency_stop', 'heartbeat_lost', 'disconnected'):
            self.stop_reason = self.stop_reason or cmd
            self.paused = False
            return
        if self.stop_reason or self.ending or self.returning:
            return
        if cmd in ('cancel', 'return', 'timeout', 'low_battery'):
            self.ending = cmd
            self.paused = False
        elif cmd in ('pause', 'resume'):
            self.paused = cmd == 'pause'

    def poll(self):
        if self.supervisor:
            self.supervisor.poll(self)
        if self.started is not None and self.clock.monotonic() - self.started >= self.timeout:
            self.command('timeout')
        if self.sock is not None:
            for _ in range(8):
                try:
                    cmd = self.sock.recv(32).decode('ascii', errors='ignore')
                except BlockingIOError:
                    break
                if cmd in COMMANDS:
                    self.command(cmd)

    @contextmanager
    def serve(self):
        RUNTIME.mkdir(exist_ok=True)
        control = self.status_path.with_suffix('.sock')
        channel = (socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                   if self.backend == 'sitl' else nullcontext())
        with self.status_path.with_suffix('.lock').open('a') as lock, channel as sock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('A campus mission is already active') from None
            if sock is not None:
                control.unlink(missing_ok=True)
                sock.bind(str(control))
                control.chmod(0o600)
                sock.setblocking(False)
                self.sock = sock
            self.publishing = True
            signals = {}
            if sock is not None and threading.current_thread() is threading.main_thread():
                signals = {s: signal.signal(s, lambda *_: self.command('cancel'))
                           for s in (signal.SIGINT, signal.SIGTERM)}
            try:
                self.update('connecting')
                yield
            except Exception as exc:
                self.update('failed', error=str(exc))
                raise
            finally:
                self.publishing = False
                if sock is not None:
                    self.sock = None
                    control.unlink(missing_ok=True)
                for sig, handler in signals.items():
                    signal.signal(sig, handler)


class Drone:
    """One blocking visit/round trip per fly() call. Control from another client."""

    def __init__(self, backend='sitl', log=None, *, supervisor=None):
        self.supervisor = supervisor
        self.path = status_path(backend)
        self.backend = backend
        self.log = log
        self._campus = None

    @property
    def campus(self):
        if self._campus is None:
            self._campus = Campus()
        return self._campus

    def plan(self, *sites):
        if not all(isinstance(s, str) for s in sites):
            raise ValueError('Expected landmark names')
        return self.campus.plan([s.upper() for s in sites])

    def goto(self, site, *, timeout=180):
        return self.fly(site, timeout=timeout)

    def fly(self, *sites, timeout=180):
        options = json.loads(os.environ.pop('HSA_TRIP','null'))
        if options:
            import trip
            plan,_ = trip.flight(self.campus,list(sites),options['origin'],options['home'])
        else:
            plan = self.plan(*sites)
        if self.backend == 'dry-run':
            from dry_run import DryRunPort, VirtualClock
            mission = Mission(plan, timeout, backend=self.backend, clock=VirtualClock(), log=self.log, supervisor=self.supervisor)
            mission.trip = options
            port = DryRunPort()
            if options:
                port.position = (*options['origin'],0.)
            with mission.serve():
                Navigator(port, self.campus, mission).run()
        elif self.backend == 'sitl':
            mission = Mission(plan, timeout, backend=self.backend, log=self.log, supervisor=self.supervisor)
            mission.trip = options
            from sitl import connect
            with mission.serve(), connect() as port:
                path = RUNTIME / 'logs' / time.strftime('navigation-%Y%m%d-%H%M%S.csv')
                with trace_file(path) as record:
                    mission.status['trace'] = str(path)
                    Navigator(port, self.campus, mission, record).run()
        else:
            raise ValueError('Unknown backend')
        return json.loads(json.dumps(dict(mission.status, live=False), allow_nan=False))

    def get_state(self):
        if not self.path.exists():
            return dict(backend=self.backend, state='idle', live=False)
        data = json.loads(self.path.read_text())
        data['live'] = self.path.with_suffix('.sock').exists() and time.time()-data['updated'] < 2
        return data

    def _request(self, action):
        if self.backend == 'dry-run':
            raise RuntimeError('Offline checks run synchronously without a command socket')
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
            client.settimeout(.5)
            try:
                client.sendto(action.encode(), str(self.path.with_suffix('.sock')))
            except (FileNotFoundError, ConnectionRefusedError):
                raise RuntimeError('No active mission') from None

    def pause(self):
        self._request('pause')

    def resume(self):
        self._request('resume')

    def return_home(self):
        self._request('return')

    def cancel(self):
        self._request('cancel')

    def emergency_stop(self):
        self._request('emergency_stop')


def probe_px4(*, device=None, baud=57600, system_id=1):
    """Read-only flight state probe. A serial device must be named explicitly."""
    from px4_port import connection, probe, serial_url
    if type(system_id) is not int or not 1 <= system_id <= 255:
        raise ValueError('Expected MAVLink system ID 1..255')
    if device is None:
        if system_id != 1 or baud != 57600:
            raise ValueError('Serial options require an explicit device')
        from sitl import system_connection
        with system_connection() as (system, _):
            return dict(backend='sitl', **probe(system))
    with connection(serial_url(device, baud), system_id) as system:
        return dict(backend='serial', **probe(system))
