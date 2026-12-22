"""Read-only headless ground station for the local campus integration test."""
import signal
import time
from mavsdk import Autopilot, ComponentType, Configuration, ConnectionResult, Mavsdk
from mavsdk.plugins.telemetry import Telemetry
from sitl import verify_sitl


def monitor():
    identity=verify_sitl()
    sdk=Mavsdk(Configuration.create_with_component_type(ComponentType.GROUND_STATION))
    try:
        if sdk.add_any_connection('udpin://127.0.0.1:14550')!=ConnectionResult.SUCCESS:
            raise RuntimeError('Simulation ground station port unavailable')
        system=sdk.first_autopilot(10.)
        if not system or system.autopilot_type()!=Autopilot.PX4 or system.get_system_id()!=1:
            raise RuntimeError('Expected local PX4 SITL')
        telemetry=Telemetry(system)
        last=None
        while system.is_connected() and verify_sitl()==identity:
            sample=(telemetry.armed(),telemetry.in_air(),telemetry.flight_mode().name)
            if sample!=last:
                print('GCS armed/in_air/mode',*sample,flush=True)
                last=sample
            time.sleep(1)
    finally:
        sdk.destroy()


if __name__=='__main__':
    signal.signal(signal.SIGTERM,signal.default_int_handler)
    try:
        monitor()
    except KeyboardInterrupt:
        pass
