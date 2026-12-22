"""Plan, execute and monitor campus drone missions."""
import argparse
import json
import math
import sys

from drone_api import BACKENDS, COMMANDS, Drone, probe_px4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    for kind in ('plan', 'fly', *COMMANDS, 'status'):
        sub = actions.add_parser(kind)
        sub.add_argument('--backend', choices=BACKENDS, default='sitl')
        if kind in ('plan', 'fly'):
            sub.add_argument('sites', nargs='+', type=str.upper)
        if kind == 'fly':
            sub.add_argument('--timeout', type=int, default=180,
                             help='Seconds until return, including pauses (default 180)')
    probe = actions.add_parser('probe', help='Read PX4 state without sending flight commands')
    probe.add_argument('--serial', help='Explicit USB serial device path. Default is local SITL')
    probe.add_argument('--baud', type=int, default=57600)
    probe.add_argument('--system-id', type=int, default=1)
    args = parser.parse_args()
    if args.action == 'probe':
        print(json.dumps(probe_px4(device=args.serial, baud=args.baud, system_id=args.system_id), indent=2))
        return 0
    drone = Drone(args.backend, log=lambda text: print(text, flush=True))
    if args.action == 'status':
        print(json.dumps(drone.get_state(), ensure_ascii=False, indent=2))
    elif args.action in COMMANDS:
        commands = {'pause': drone.pause, 'resume': drone.resume,
                    'cancel': drone.cancel, 'return': drone.return_home}
        commands[args.action]()
        print('Requested', args.action)
    elif args.action == 'plan':
        for name, points in drone.plan(*args.sites):
            distance = sum(map(math.dist, points, points[1:]))
            print(f'{name} ({distance:.2f} m)   ' + ' -> '.join(map(str, points)))
    else:
        result = drone.fly(*args.sites, timeout=args.timeout)
        print(result['backend'], result['state'], flush=True)
        return 0 if result['state'] in ('completed','returned') else 2
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
