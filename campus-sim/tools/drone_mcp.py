"""IF-MCP stdio server for one simulated campus vehicle."""
import argparse
import asyncio
import json
import math
import trip

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.stdio import stdio_server
from jsonschema import Draft202012Validator

from drone_api import BACKENDS
from mcp_jobs import Jobs
from mcp_contract import bind_schema
from operations import SKILLS, stops


def build_server(jobs):
    spec = jobs.spec
    validator = Draft202012Validator(bind_schema(spec.STATE,jobs.agent_id))

    def checked_state(task_id=None):
        value = jobs.state(task_id)
        validator.validate(value)
        return value

    server = Server(spec.AGENT.split('-')[0]+'-mcp', version='1.0.0', instructions=(
        f'Simulation only. Call {jobs.action} once, then poll task_status or read the state every 250 ms '
        'until done. A 1 s loss of polling requests an emergency stop.'))
    profile = jobs.profile

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=name, description=description, inputSchema=schema,
                           outputSchema=bind_schema(spec.output_schema(name),jobs.agent_id),
                           annotations=types.ToolAnnotations(
                               readOnlyHint=name in ('plan_route','plan_trip','task_status'),
                               destructiveHint=name not in ('plan_route','plan_trip','task_status'),
                               openWorldHint=False),
                           _meta={'hsa/device': profile})
                for name, (description, schema) in spec.TOOLS.items()]

    @server.list_resources()
    async def list_resources():
        return [types.Resource(uri=jobs.uri, name=jobs.agent_id+' state', mimeType='application/json',
                               description='Latest telemetry and task receipt. Read every 250 ms while active.')]

    @server.read_resource()
    async def read_resource(uri):
        if str(uri) != jobs.uri:
            raise ValueError('Unknown vehicle resource')
        text = json.dumps(checked_state(), allow_nan=False)
        return [ReadResourceContents(text, mime_type='application/json')]

    @server.call_tool(validate_input=True)
    async def call_tool(name, arguments):
        if name not in spec.TOOLS:
            raise ValueError('Unknown tool')
        options = arguments.get('trip')
        if name=='start_trip':
            name,arguments = arguments['command']['action'],arguments['command']['args']
        if name in ('plan_route','plan_trip',jobs.action,*SKILLS):
            sites = stops(name,arguments)
            # Planning never holds up a stop request on the event loop.
            if options:
                route = await asyncio.to_thread(trip.preview,jobs.vehicle,sites,options)
            else:
                route = await asyncio.to_thread(jobs.vehicle.plan, *sites)
            if name not in ('plan_route','plan_trip'):
                return jobs.start(sites,arguments.get('timeout_s',180),action=name,args=arguments,route=route,trip=options)
            return dict(agent_id=jobs.agent_id, backend=jobs.backend,
                        legs=[dict(site=site, points_m=[list(p) for p in path],
                                   length_m=round(sum(map(math.dist, path, path[1:])), 3))
                              for site, path in route])
        if name == 'task_status':
            return checked_state(arguments['task_id'])
        return jobs.control(name, arguments.get('task_id'))

    return server


async def run(backend, rover=False, agent_id=None, home_xy=None):
    jobs = Jobs(backend, rover=rover,agent_id=agent_id,home_xy=home_xy)
    server = build_server(jobs)
    try:
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())
    finally:
        jobs.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', choices=BACKENDS, default='dry-run')
    parser.add_argument('--rover',action='store_true')
    parser.add_argument('--agent-id')
    parser.add_argument('--home-xy',nargs=2,type=float)
    args = parser.parse_args()
    asyncio.run(run(args.backend, args.rover, args.agent_id, args.home_xy))
