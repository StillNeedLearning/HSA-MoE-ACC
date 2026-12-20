"""Read-only ZCU102 hwmon power sampling; never calculate power from V * I.

hwmon units: in*_input mV, curr*_input mA, power*_input microW.
Default total covers ONLY VCCINT, VCCBRAM and VCCAUX, never the whole board.
INA226 component-to-rail mapping: UG1182, power-monitor address table.
"""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import statistics
import tempfile
import threading
import time
import unittest


RAILS = dict(zip(
    ('u76', 'u77', 'u78', 'u87', 'u85', 'u86', 'u93', 'u88', 'u15', 'u92',
     'u79', 'u81', 'u80', 'u84', 'u16', 'u65', 'u74', 'u75'),
    ('VCCPSINTFP', 'VCCPSINTLP', 'VCCPSAUX', 'VCCPSPLL', 'MGTRAVCC', 'MGTRAVTT',
     'VCCO_PSDDR_504', 'VCCOPS', 'VCCOPS3', 'VCCPSDDRPLL', 'VCCINT', 'VCCBRAM',
     'VCCAUX', 'VCC1V2', 'VCC3V3', 'VADJ_FMC', 'MGTAVCC', 'MGTAVTT')))
PL_CORE = ('VCCINT', 'VCCBRAM', 'VCCAUX')
PS_CORE = ('VCCPSINTFP', 'VCCPSINTLP', 'VCCPSAUX', 'VCCPSPLL')
SCOPE = 'Measured PL core rail sum: VCCINT + VCCBRAM + VCCAUX; NOT board input power'


def utc():
    return datetime.now(timezone.utc).isoformat()


def stamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')


def read_text(path):
    try:
        return Path(path).read_text().strip().strip('\0')
    except (OSError, UnicodeError):
        return None


def number(path, divisor=1):
    try:
        return int(Path(path).read_text().strip()) / divisor, None
    except (OSError, ValueError) as exc:
        return None, type(exc).__name__ + ': ' + str(exc)


def provider_info(node, iio_root):
    """Resolve iio-hwmon phandle to physical I2C device; no I2C transactions."""
    of_node = node / 'device/of_node'
    try:
        channels = (of_node / 'io-channels').read_bytes()
    except OSError:
        channels = b''
    phandle = channels[:4] if len(channels) >= 8 else None
    result = {'device': str((node / 'device').resolve()), 'iio': None, 'settings': {}}
    result['source_key'] = ('iio-phandle:' + phandle.hex()) if phandle else result['device']
    for device in sorted(Path(iio_root).glob('iio:device*')):
        try:
            match = phandle is not None and (device / 'of_node/phandle').read_bytes() == phandle
        except OSError:
            match = False
        if match:
            result['iio'] = str(device.resolve())
            result['dt_label'] = read_text(device / 'of_node/label')
            result['compatible'] = read_text(device / 'of_node/compatible')
            result['i2c_device'] = device.resolve().parent.name
            for name in ('in_sampling_frequency', 'in_oversampling_ratio', 'in_voltage0_integration_time',
                         'in_voltage1_integration_time', 'in_voltage1_scale', 'in_power2_scale', 'in_current3_scale'):
                result['settings'][name] = read_text(device / name)
            try:
                result['shunt_resistor_micro_ohms'] = int.from_bytes(
                    (device / 'of_node/shunt-resistor').read_bytes(), 'big')
            except OSError:
                result['shunt_resistor_micro_ohms'] = None
            break
    return result


def probe(hwmon_root='/sys/class/hwmon', iio_root='/sys/bus/iio/devices'):
    nodes = []
    for node in sorted(Path(hwmon_root).glob('hwmon*')):
        name = read_text(node / 'name') or node.name
        provider = provider_info(node, iio_root)
        reference = re.fullmatch(r'ina226[-_](u\d+)', name.lower())
        chip = reference[1] if reference else None
        inputs = {}
        for path in sorted(node.glob('*_input')):
            if re.fullmatch(r'(in|curr|power)\d+_input', path.name):
                value, error = number(path, 1000 if path.name.startswith('power') else 1)
                unit = 'mW' if path.name.startswith('power') else ('mA' if path.name.startswith('curr') else 'mV')
                inputs[path.name] = {
                    'value': value, 'unit': unit,
                    'label': read_text(node / path.name.replace('_input', '_label')), 'error': error}
        # INA226 IIO channel 0 is shunt voltage; channel 1 is bus voltage.
        if not inputs:
            continue
        nodes.append({'id': node.name, 'path': str(node), 'name': name, 'reference': chip,
                      'rail': RAILS.get(chip), 'mapping_source': 'UG1182 power-monitor table' if chip else None,
                      'domain': 'PL' if chip in ('u79', 'u81', 'u80', 'u84', 'u16', 'u65', 'u74', 'u75') else
                      ('PS' if chip else 'unmapped'), 'provider': provider, 'inputs': inputs,
                      'bus_voltage_input': 'in2_input' if chip else None,
                      'power_input': 'power1_input' if 'power1_input' in inputs else None})
    present = {node['rail'] for node in nodes if node['rail']}
    return {'schema': 'zcu102-power-probe-v1', 'evidence': 'board', 'utc': utc(), 'nodes': nodes,
            'missing_expected_rails': sorted(set(RAILS.values()) - present), 'board_input_power_w': None,
            'board_input_note': 'No verified whole-board input power channel; regulator vin is voltage only',
            'default_rails': list(PL_CORE), 'scope': SCOPE,
            'notes': ['Power is read directly, never reconstructed from voltage/current.',
                      'Channels are read sequentially, not simultaneously; zero readings remain zero.']}


def select_rails(inventory, names=PL_CORE):
    names = tuple(names)
    if not names or len(set(names)) != len(names):
        raise ValueError('Empty or duplicate rail selection')
    # Multi-rail automatic sums are limited to documented disjoint core supplies.
    if len(names) > 1 and not (set(names) <= set(PL_CORE) or set(names) <= set(PS_CORE)):
        raise ValueError('Unverified parent/child topology; select one rail or a disjoint core group')
    selected, keys = [], set()
    for name in names:
        matches = [n for n in inventory['nodes'] if n['rail'] == name and n['power_input']]
        if len(matches) != 1:
            raise ValueError('Missing or duplicate power channel: ' + name)
        node = matches[0]
        key = node['provider']['source_key']
        if key in keys:
            raise ValueError('Duplicate physical power provider')
        keys.add(key)
        selected.append(node['id'])
    return selected


def snapshot(inventory, selected):
    started = time.monotonic_ns()
    readings = {}
    for node in inventory['nodes']:
        values, errors = {}, {}
        for key in node['inputs']:
            value, error = number(Path(node['path']) / key, 1000 if key.startswith('power') else 1)
            if key.startswith('power') and value is not None and value < 0:
                value, error = None, 'Negative power reading'
            values[key] = value
            if error:
                errors[key] = error
        readings[node['id']] = {'inputs': values, 'errors': errors,
                                'power_mw': values.get(node['power_input']),
                                'voltage_mv': values.get(node['bus_voltage_input']),
                                'current_ma': values.get('curr1_input')}
    powers = [readings[key]['power_mw'] for key in selected]
    total = sum(powers) / 1000 if powers and all(p is not None for p in powers) else None
    return {'utc': utc(), 'monotonic_ns': (started + time.monotonic_ns()) // 2,
            'read_span_ms': (time.monotonic_ns() - started) / 1e6, 'rails': readings, 'selected_power_w': total}


def stats(values):
    valid = [x for x in values if x is not None and math.isfinite(x)]
    return {'mean': statistics.mean(valid) if valid else None, 'peak': max(valid) if valid else None,
            'count': len(valid), 'missing_count': len(values) - len(valid)}


def summarize(samples):
    if len(samples) < 2:
        raise ValueError('At least two timestamped samples required')
    duration = (samples[-1]['monotonic_ns'] - samples[0]['monotonic_ns']) / 1e9
    if duration <= 0:
        raise ValueError('Sample timestamps must increase')
    powers = [s['selected_power_w'] for s in samples]
    energy = 0.0 if all(p is not None for p in powers) else None
    for left, right in zip(samples, samples[1:]):
        elapsed = (right['monotonic_ns'] - left['monotonic_ns']) / 1e9
        # Monotonic clocks can repeat on coarse-resolution hosts. Equal
        # timestamps contribute zero area; only backwards time is invalid.
        if elapsed < 0:
            raise ValueError('Non-monotonic samples')
        if energy is not None:
            energy += elapsed * (left['selected_power_w'] + right['selected_power_w']) / 2
    rails = {}
    for key in samples[0]['rails']:
        rails[key] = {metric: stats([s['rails'][key][metric] for s in samples])
                      for metric in ('power_mw', 'voltage_mv', 'current_ma')}
    return {'duration_s': duration, 'sample_count': len(samples),
            'observed_mean_period_s': duration / (len(samples) - 1),
            'read_span_ms': stats([s.get('read_span_ms') for s in samples]), 'selected_power_w': stats(powers),
            'sampled_energy_j': energy, 'time_weighted_power_w': energy / duration if energy is not None else None,
            'integration': 'Trapezoids between measured samples only; missing samples invalidate total energy',
            'rails': rails}


class PowerSampler:
    """Background sysfs poller; interval is not the INA226 conversion period."""
    def __init__(self, inventory, names=PL_CORE, interval=0.1):
        if not math.isfinite(interval) or interval < .01:
            raise ValueError('Finite interval >= 10 ms required')
        self.inventory = inventory
        self.names = list(names)
        self.selected = select_rails(inventory, names)
        self.interval = interval
        self.samples = []
        self.error = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        try:
            deadline = time.monotonic()
            while True:
                self.samples.append(snapshot(self.inventory, self.selected))
                self._ready.set()
                deadline = max(deadline + self.interval, time.monotonic())
                if self._stop.wait(max(0, deadline - time.monotonic())):
                    break
            self.samples.append(snapshot(self.inventory, self.selected))
        except Exception as exc:
            self.error = repr(exc)
        finally:
            self._ready.set()

    def start(self):
        self._thread.start()
        if not self._ready.wait(10) or self.error:
            raise RuntimeError(self.error or 'Sensor startup timeout')
        return self

    def stop(self):
        self._stop.set()
        self._thread.join(10)
        if self._thread.is_alive() or self.error:
            raise RuntimeError(self.error or 'Sensor read did not stop')
        return {'selected_rails': self.names, 'poll_interval_s': self.interval,
                'summary': summarize(self.samples), 'samples': self.samples}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for index, chip in enumerate(('u79', 'u81', 'u80')):
            node = self.root / ('hwmon' + str(index))
            node.mkdir()
            for key, value in {'name': 'ina226_' + chip, 'power1_input': '1000000', 'in1_input': '2',
                               'in2_input': '850', 'curr1_input': '123'}.items():
                (node / key).write_text(value)
        self.inventory = probe(self.root, self.root / 'no-iio')

    def test_units(self):
        sample = snapshot(self.inventory, select_rails(self.inventory))
        self.assertEqual(sample['selected_power_w'], 3)
        self.assertEqual(sample['rails']['hwmon0']['voltage_mv'], 850)
        self.assertEqual(sample['rails']['hwmon0']['current_ma'], 123)
        self.assertEqual(sample['rails']['hwmon0']['power_mw'], 1000)

    def test_missing_and_malformed(self):
        (self.root / 'hwmon0/power1_input').unlink()
        (self.root / 'hwmon1/curr1_input').write_text('invalid')
        sample = snapshot(self.inventory, select_rails(self.inventory))
        self.assertIsNone(sample['selected_power_w'])
        self.assertIsNone(sample['rails']['hwmon1']['current_ma'])
        self.assertIsNone(probe(self.root)['board_input_power_w'])

    def test_duplicate_and_parent(self):
        for names in [('VCCINT', 'VCCINT'), ('VCCINT', 'BOARD_12V'), ('VCCINT', 'unknown')]:
            with self.assertRaises(ValueError):
                select_rails(self.inventory, names)
        self.inventory['nodes'][1]['provider']['source_key'] = self.inventory['nodes'][0]['provider']['source_key']
        with self.assertRaises(ValueError):
            select_rails(self.inventory)

    def test_empty_probe(self):
        self.assertEqual(probe(self.root / 'empty')['nodes'], [])
        with self.assertRaises(ValueError):
            select_rails(probe(self.root / 'empty'))

    def test_background(self):
        sampler = PowerSampler(self.inventory, interval=.01).start()
        time.sleep(.03)
        result = sampler.stop()
        self.assertGreaterEqual(result['summary']['sample_count'], 2)
        self.assertAlmostEqual(result['summary']['time_weighted_power_w'], 3)

    def test_equal_clock_ticks(self):
        samples = [{'monotonic_ns': t, 'selected_power_w': p, 'rails': {}}
                   for t, p in [(0, 1), (0, 1), (1000000000, 1)]]
        self.assertEqual(summarize(samples)['sampled_energy_j'], 1)
        samples[1]['monotonic_ns'] = -1
        with self.assertRaises(ValueError):
            summarize(samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--probe', action='store_true')
    mode.add_argument('--sample', type=float, metavar='SECONDS')
    mode.add_argument('--self-test', action='store_true')
    parser.add_argument('--hwmon-root', default='/sys/class/hwmon')
    parser.add_argument('--interval', type=float, default=.1)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(MonitorTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    inventory = probe(args.hwmon_root)
    result = inventory
    if args.sample is not None:
        if not math.isfinite(args.sample) or args.sample < 5:
            parser.error('Sampling window must be finite and >= 5 seconds')
        sampler = PowerSampler(inventory, interval=args.interval).start()
        time.sleep(args.sample)
        result = {'inventory': inventory, 'window': sampler.stop()}
    encoded = json.dumps(result, indent=2, allow_nan=False) + '\n'
    if args.output:
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(encoded)
    else:
        print(encoded, end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
