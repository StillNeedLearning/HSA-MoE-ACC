"""Offline safety checks for the IF-MCP worker. No SDK, sockets or simulator required."""
from pathlib import Path
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from drone_api import Mission
from dry_run import DryRunPort, VirtualClock
from mcp_flight import PACKET, Supervisor
from mcp_jobs import Jobs
from mcp_contract import contract
from x500_nav import Navigator


class JobTests(unittest.TestCase):
    def run_stop(self, site, predicate):
        jobs = Jobs('dry-run')
        vehicle = DryRunPort()
        mission = Mission(jobs.drone.plan(site), 180, clock=VirtualClock())
        def stop(phase, sample):
            if predicate(phase, sample):
                mission.command('emergency_stop')
        Navigator(vehicle, jobs.drone.campus, mission, stop).run()
        return mission.status, vehicle

    def test_export_matches_contract(self):
        path = Path(__file__).resolve().parents[1] / 'docs/if-mcp-v1.json'
        self.assertEqual(json.loads(path.read_text()), contract())

    def test_emergency_stop_before_motion(self):
        state, port = self.run_stop('TOWER', lambda phase, s: phase == 'ready')
        self.assertEqual(state['state'], 'stopped')
        self.assertFalse(port.armed)

    def test_stop_over_roof_requires_intervention(self):
        state, port = self.run_stop('DOCK', lambda phase, s: s.xyz[0] > 3)
        self.assertEqual(state['state'], 'holding')
        self.assertTrue(state['requires_intervention'])
        self.assertTrue(port.armed and port.flying and not port.tracking)

    def test_stop_overrides_return(self):
        state, port = self.run_stop('TOWER', lambda phase, s: phase == 'returning')
        self.assertEqual(state['state'], 'stopped')
        self.assertFalse(port.flying or port.armed)
        self.assertEqual(state['visited'], ['TOWER'])
        self.assertGreater(port.position[1], 7)

    def test_heartbeat_gap_not_hidden_by_late_renewal(self):
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        link = Supervisor('case', 'sitl', r)
        now = time.monotonic()
        os.write(w, PACKET.pack(b'H', now-2)+PACKET.pack(b'H', now))
        m = Mission([], 60)
        link.poll(m)
        self.assertEqual(m.stop_reason, 'heartbeat_lost')

    def test_eof_preempts_pause(self):
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        link = Supervisor('case', 'sitl', r)
        os.close(w)
        m = Mission([], 60)
        m.command('pause')
        link.poll(m)
        self.assertFalse(m.paused)
        self.assertEqual(m.stop_reason, 'disconnected')

    def test_busy_and_stale_tasks_rejected(self):
        with tempfile.TemporaryDirectory() as path, patch('drone_api.RUNTIME', Path(path)):
            jobs = Jobs('dry-run')
            with self.assertRaises(ValueError):
                jobs.control('abort', '0'*32)
            with self.assertRaises(ValueError):
                jobs.state('f'*32)
            with self.assertRaises(ValueError):
                jobs.start(['TOWER'], False)
            with self.assertRaises(ValueError):
                Jobs('serial')
