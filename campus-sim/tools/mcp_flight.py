"""Child process for one supervised mission. Its stdout is never MCP transport."""
import os
import json
import struct
import sys
import time

from drone_api import Drone

PACKET = struct.Struct('!cd')
WATCHDOG_S = 1.0
COMMAND = {b'P': 'pause', b'R': 'resume', b'B': 'return', b'C': 'cancel', b'S': 'emergency_stop'}


class Supervisor:
    """Read a private, one-way pipe while flying, even if the server dies."""
    def __init__(self, task_id, backend, fd=0):
        self.task_id = task_id
        self.fd = fd
        self.slow_dry_run = backend == 'dry-run'
        self.buffer = bytearray()
        self.last = None
        os.set_blocking(fd, False)

    def poll(self, mission):
        if self.slow_dry_run:
            time.sleep(.006)  # leave a window for the test client to pause or stop
        try:
            data = os.read(self.fd, 4096)
        except BlockingIOError:
            data = None
        if data == b'':
            mission.command('disconnected')
            return
        if data:
            self.buffer.extend(data)
        while len(self.buffer) >= PACKET.size:
            code, stamp = PACKET.unpack_from(self.buffer)
            if code==b'N':
                end = PACKET.size+int(stamp)
                if len(self.buffer)<end:
                    break
                uid,trip,config = json.loads(self.buffer[PACKET.size:end])
                self.buffer = self.buffer[end:]
                if mission.status['state']=='handoff' and trip['previous']==mission.status['task_id']:
                    mission.next_trip = (uid,trip,config)
                continue
            del self.buffer[:PACKET.size]
            if self.last is not None and stamp - self.last >= WATCHDOG_S:
                mission.command('heartbeat_lost')
            self.last = stamp
            if code in COMMAND:
                mission.command(COMMAND[code])
        if self.last is None or time.monotonic() - self.last >= WATCHDOG_S:
            mission.command('heartbeat_lost')


if __name__ == '__main__':
    backend, task, seconds, *sites = sys.argv[1:]
    drone = Drone(backend, supervisor=Supervisor(task, backend))
    drone.fly(*sites, timeout=int(seconds))
