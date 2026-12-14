"""Run a second, interrupted test flight *only* through the campus SITL command."""
import json
import math
import subprocess
import time

from drone_api import STATUS, RUNTIME

COMMAND = RUNTIME.parent / 'drone'


def main():
    proc = subprocess.Popen([COMMAND, 'fly', 'ZONE_A', '--timeout', '55'])

    def until(test, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and proc.poll() is None:
            if STATUS.exists():
                data = json.loads(STATUS.read_text())
                if data['pid'] == proc.pid and test(data):
                    return data
            time.sleep(.1)
        raise RuntimeError('Expected state not reached')

    def send(action):
        subprocess.run([COMMAND, action], check=True)

    try:
        until(lambda d: d['state'] == 'flying' and d['xyz'][1] > 1, 40)
        send('pause')
        first = until(lambda d: d['state'] == 'paused' and d['speed_m_s'] < .15, 6)
        time.sleep(1.5)
        last = until(lambda d: d['state'] == 'paused', 2)
        drift = math.dist(first['xyz'], last['xyz'])
        print(f'Station keeping drift over 1.5 s: {drift:.3f} m', flush=True)
        if drift > .25:
            raise RuntimeError('Pause drift above tolerance')
        send('resume')
        until(lambda d: d['state'] == 'flying' and d['xyz'][0] > 3, 20)
        send('cancel')
        until(lambda d: d['state'] == 'returning', 5)
        code = proc.wait(timeout=50)
        result = json.loads(STATUS.read_text())
        if (code != 2 or result['state'] != 'cancelled' or result['visited'] != ['BASE']
                or result['armed'] or result['in_air'] or result['landing_error_m'] > .3):
            raise RuntimeError('Cancellation or landing not confirmed')
        print('PASS: pause, resume, mid-edge cancellation, return, disarm')
    finally:
        if proc.poll() is None:
            proc.terminate()  # The mission supervisor converts SIGTERM to return.
            proc.wait(timeout=80)


if __name__ == '__main__':
    main()
