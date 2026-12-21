"""One supervised asynchronous vehicle task per server. No remote host or serial options."""
from collections import OrderedDict
import fcntl
import json
import math
from operations import World, validate
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from drone_api import BACKENDS, Drone, RUNTIME
import mcp_contract
from mcp_contract import TERMINAL
from mcp_flight import COMMAND, PACKET

CODES = {name: code for code, name in COMMAND.items()}
CODES['return_home'] = CODES.pop('return')
CODES['abort'] = CODES.pop('cancel')


class Jobs:
    def __init__(self, backend, *, rover=False, agent_id=None, home_xy=None):
        if backend not in BACKENDS:
            raise ValueError('Only simulation backends are supported')
        self.backend = backend
        if rover:
            import rover_contract
            self.spec = rover_contract
            self.vehicle = rover_contract.Rover(backend,agent_id if agent_id is not None else self.spec.AGENT,home_xy)
            self.action = 'drive'
        else:
            if agent_id not in (None,mcp_contract.AGENT) or home_xy is not None:
                raise ValueError('Only one X500 is available')
            self.spec = mcp_contract
            self.vehicle = self.drone = Drone(backend)
            self.action = 'fly'
        self.agent_id = agent_id or self.spec.AGENT
        self.uri = f'agent://{self.agent_id}/state'
        self.profile = dict(self.spec.PROFILE, backend=backend, agent_id=self.agent_id, state_uri=self.uri)
        if rover:
            self.profile['home_m'] = [*self.vehicle.home,0.]
        self.process = None
        self.task_id = None
        self.last = {}
        self.history = OrderedDict()
        self.world = World(backend)

    def payload(self,*args):
        result = self.spec.state_payload(*args)
        result.update(self.world.state(self.agent_id),agent_id=self.agent_id)
        return result

    def refresh(self):
        child = self.process
        if child is None:
            return
        rc = child.poll()
        snapshot = self.vehicle.get_state()
        if snapshot.get('task_id') == self.task_id:
            self.last = snapshot
        if rc is None:
            return
        child.stdin.close()
        self.process = None
        if self.last.get('state') not in TERMINAL:
            self.last.update(state='failed', error='Vehicle worker exited without confirmation')
        self.history[self.task_id] = self.payload(self.last, self.backend, self.task_id, False)
        if len(self.history) > 32:
            self.history.popitem(last=False)

    def send(self, code):
        if self.process is None:
            return
        try:
            os.write(self.process.stdin.fileno(), PACKET.pack(code, time.monotonic()))
        except BlockingIOError:
            raise RuntimeError('Command pipe busy') from None
        except BrokenPipeError:
            self.refresh()

    def state(self, task_id=None):
        self.refresh()
        if task_id and task_id in self.history:
            return self.history[task_id]
        if task_id and task_id != self.task_id:
            raise ValueError('Unknown task_id for this session')
        if self.process is not None:
            self.send(b'H')
        if not self.task_id:
            # An unrelated CLI task can be observed, never adopted or controlled.
            raw = self.vehicle.get_state()
            if raw.get('live'):
                return self.payload(raw, self.backend, None, True)
            if raw.get('state') in TERMINAL:
                return self.payload(raw, self.backend, None, False)
        return self.payload(self.last, self.backend, self.task_id, self.process is not None)

    def start(self, sites, timeout, *, action=None, args=None, route=None,trip=None):
        self.refresh()
        if trip and action=='recharge' and trip['home']:
            raise ValueError('Charge at the station before scheduling departure')
        if trip and ('previous' in trip or 'via' in trip):
            return self.advance(trip,action,args,route)
        if self.process is not None:
            raise ValueError('A task is already active')
        if self.last.get('requires_intervention'):
            raise ValueError('Check the simulated vehicle before starting a new session')
        if type(timeout) is not int or not 1 <= timeout <= 1800:
            raise ValueError('timeout_s must be an integer from 1 to 1800')
        RUNTIME.mkdir(exist_ok=True)
        with self.vehicle.path.with_suffix('.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('Vehicle already controlled by another process') from None
        task_id = uuid4().hex
        if self.action == 'drive':
            argv = self.vehicle.worker(self.backend,task_id,timeout,sites)
        else:
            python = RUNTIME / 'venv/bin/python' if self.backend == 'sitl' else sys.executable
            argv = [python, '-B', Path(__file__).with_name('mcp_flight.py'), self.backend,
                    task_id, str(timeout), *sites]
        # Keep native MAVSDK output off the MCP JSON-RPC stream.
        action = action or self.action
        args = args if args is not None else {'sites':sites}
        route = route or self.vehicle.plan(*sites)
        lengths = [sum(map(math.dist,path,path[1:])) for _,path in route]
        with self.world.reserve(self.agent_id,args) as locks:
            costs = validate(self.profile,self.world.state(self.agent_id),action,args,lengths)
            op = json.dumps([self.agent_id,action,args,costs],allow_nan=False)
            child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     env=dict(os.environ,HSA_SIM_OPERATION=op,HSA_TRIP=json.dumps(trip)),pass_fds=locks,
                                     start_new_session=True, bufsize=0)
        self.process, self.task_id = child, task_id
        self.last = {'state': 'queued','skill':action}
        os.set_blocking(child.stdin.fileno(), False)
        self.send(b'H')
        return self.ack(action)

    def advance(self,trip,action,args,route):
        # Atomic submission to the same supervised flight. Never start a
        # second PX4 client or transfer cargo reservations between workers.
        if (self.action!='fly' or self.process is None or trip.get('previous')!=self.task_id
                or self.last.get('state')!='handoff' or trip.get('via')!=self.last.get('target')
                or time.monotonic()+.35>=self.last.get('handoff_until',0)
                or action not in ('fly','navigate','inspect','recharge')):
            raise ValueError('Flight handoff unavailable')
        lengths = [sum(map(math.dist,path,path[1:])) for _,path in route]
        costs = validate(self.profile,self.world.state(self.agent_id),action,args,lengths)
        uid = uuid4().hex
        message = json.dumps([uid,trip,[self.agent_id,action,args,costs]],allow_nan=False).encode()
        packet = PACKET.pack(b'N',len(message))+message
        if len(packet)>4096 or os.write(self.process.stdin.fileno(),packet)!=len(packet):
            raise RuntimeError('Continuation unavailable')
        self.history[self.task_id] = self.payload(self.last,self.backend,self.task_id,False)
        self.task_id = uid
        self.last = {'state':'queued','skill':action}
        return self.ack(action)

    def ack(self, name):
        return dict(agent_id=self.agent_id, backend=self.backend, task_id=self.task_id,
                    accepted=True, action=name)

    def control(self, name, task_id=None):
        self.refresh()
        if self.process is None or self.last.get('state') in TERMINAL:
            raise ValueError('No active task in this session')
        if name != 'emergency_stop' and task_id != self.task_id:
            raise ValueError('Stale or unknown task_id')
        phase = self.last['state']
        if name in ('pause', 'resume') and phase=='charging':
            raise ValueError('Cannot pause charging')
        if name in ('pause', 'resume') and (phase in ('returning', 'landing', 'stopping')
                                             or self.last.get('reason')):
            raise ValueError('Cannot pause or resume during shutdown or return')
        if name == 'resume' and phase != 'paused':
            raise ValueError('Task is not paused')
        self.send(CODES[name])
        return self.ack(name)

    def close(self):
        if self.process is not None:
            # EOF is a stop, even if no further calls can arrive.
            self.process.stdin.close()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                # The independent worker finishes braking/landing with its own timeouts.
                pass
