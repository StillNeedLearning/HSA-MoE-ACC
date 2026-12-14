"""Device-free benchmark fixtures and local server. No V1 or web dispatch imports."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
from pathlib import Path
import socket
import subprocess
from types import SimpleNamespace

import httpx
import mcp_contract
import model_config
import rover_contract
from operations import initial

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT/'benchmarks/dispatch-v1.json'
RUNTIME = ROOT/'.runtime/lfm3'
SERVER = RUNTIME/'llama-b12977/llama-server'
WEIGHTS = RUNTIME/'LFM3-Omni-2B-Q4_K_M.gguf'
FLAGS = ('--offline --no-mmproj --no-ui --jinja --reasoning off --temp 0 '
         '-ngl 0 -c 8192 -np 1 -t 4 -tb 4 --cache-ram 256 -ub 64').split()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def synthetic_devices(case):
    # No connection handles, live inventory, previous decisions, or labels.
    cargo = initial()['cargo']
    if 'med8' in case:
        next(c for c in cargo if c['id']=='MED8')['site'] = case['med8']
    devices = []
    links = {}
    for spec,battery in zip((mcp_contract,rover_contract),case['battery'],strict=True):
        tools = {n:SimpleNamespace(description=d,inputSchema=s) for n,(d,s) in spec.TOOLS.items()}
        p = spec.PROFILE
        device = dict(live=False,state='idle',done=True,sim_battery_pct=battery,
                      position_m=p.get('home_m',[0.,0.,0.]),payload_kg=0,cargo=cargo)
        devices.append((tools,p,device))
        links[p['agent_id']] = (None,tools,p)
    return devices,links


def canonical(calls):
    # Order of devices is immaterial; order of waypoints is part of the answer.
    return sorted([(uid,'navigate' if action in ('drive','fly') else action,args)
                   for uid,action,args in calls],key=lambda c:c[0])


def score(expected,actual):
    if actual is None:
        return False
    return canonical(expected)==canonical(actual)


@asynccontextmanager
async def isolated_server(*,weights=None,alias=None,flags=None):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    proc = subprocess.Popen([SERVER,'-m',weights or WEIGHTS,'--alias',alias or model_config.LOCAL_MODEL,
                             '--host','127.0.0.1','--port',str(port),*(flags if flags is not None else FLAGS)],
                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    previous = model_config.LOCAL_URL
    try:
        async with httpx.AsyncClient(trust_env=False,timeout=2.) as probe:
            async with asyncio.timeout(60):
                while True:
                    if proc.poll() is not None:
                        raise RuntimeError(f'Local benchmark server exited ({proc.returncode})')
                    try:
                        if (await probe.get(base+'/health')).status_code==200:
                            break
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(.25)
        model_config.LOCAL_URL = base+'/v1'
        yield
    finally:
        model_config.LOCAL_URL = previous
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
