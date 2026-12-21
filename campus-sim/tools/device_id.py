"""Stable names shared by the registry, MCP service and standalone drive worker."""
import re

DEVICE_ID = r'[a-z][a-z0-9]{0,15}-[0-9]{2,4}'
DRONE = 'drone-01'
ROVER = 'rover-01'


def validate_id(value):
    if not isinstance(value, str) or not re.fullmatch(DEVICE_ID, value):
        raise ValueError('Invalid device ID')
    return value
