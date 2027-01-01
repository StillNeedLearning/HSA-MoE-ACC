"""Proposed E4 PS commit protocol over the existing aligned runtime API.

No CSR/opcode is allocated. Requires exclusive ownership of all affected DDR
lines and an already stopped/drained Verify. Partial failure quarantines the
session; software must not pretend physical DDR writes can be rolled back.
"""
from dataclasses import dataclass
import hashlib


@dataclass(frozen=True)
class RoundIdentity:
    request: str
    epoch: int
    round_id: int
    program_hash: str
    layout_hash: str

    def __post_init__(self):
        if not self.request or not self.program_hash or not self.layout_hash:
            raise ValueError('Missing request or artifact identity')
        if any(type(v) is not int or v < 0 for v in (self.epoch, self.round_id)):
            raise ValueError('Invalid epoch/round')


@dataclass(frozen=True)
class LineUpdate:
    address: int
    mask: int
    data: bytes


def make_lines(patches, allowed_regions, capacity):
    """Merge byte patches into masked 64B lines; no unchecked DDR destination."""
    lines = {}
    for address, payload, _kind in patches:
        payload = bytes(payload)
        if type(address) is not int or address < 0 or not payload or address+len(payload) > capacity:
            raise ValueError('Invalid destination range')
        if not any(base <= address and address+len(payload) <= base+size
                   for base, size in allowed_regions):
            raise ValueError('Destination is outside owned state')
        for offset, value in enumerate(payload):
            absolute = address + offset
            line, lane = absolute & ~63, absolute & 63
            if line+64 > capacity:
                raise ValueError('Aligned line exceeds transport window')
            mask, data = lines.setdefault(line, [0, bytearray(64)])
            if mask & (1 << lane):
                raise ValueError('Overlapping commit patches')
            data[lane] = value
            lines[line][0] |= 1 << lane
    if not lines:
        raise ValueError('Empty commit')
    return tuple(LineUpdate(address, mask, bytes(data)) for address, (mask, data) in sorted(lines.items()))


class RuntimeCommitPort:
    """Adapter to HSAShellRuntime, supplied by integration owner after preflight.

    Calls only public methods; no board access happens on construction. All
    operations assume sole runtime/DDR ownership. Completion applies to this
    CPU-mediated path, not a not-yet-implemented PL COMMIT instruction.
    """
    def __init__(self, runtime, capacity):
        self.runtime, self.capacity = runtime, capacity

    def drain(self):
        self.runtime.stop_and_drain()

    def read(self, address, length):
        return self.runtime.read_ddr(address, length)

    def write(self, address, data):
        self.runtime.write_ddr(address, data, verify_sha=True)


class CommitCoordinator:
    """VERIFY_DONE -> DECIDED -> COMMITTING -> COMMITTED, else quarantine.

    Identity is owned by the session, not trusted from a network message.
    Persistence across process restart is not implemented. Reset/recovery needs
    a new epoch plus restoration of the last fully committed prefix by caller.
    """
    def __init__(self, port, identity, state_pos, max_rows):
        if max_rows not in (1, 2, 4) or type(state_pos) is not int or state_pos < -1:
            raise ValueError('Invalid group geometry')
        self.port, self.identity = port, identity
        self.state_pos, self.max_rows = state_pos, max_rows
        self.state = 'VERIFY_DONE'
        self.plan = None
        self.commit_record = None

    def decide(self, identity, accepted, pending_token, lines):
        if self.state != 'VERIFY_DONE' or identity != self.identity:
            raise ValueError('Stale identity or already decided')
        if type(accepted) is not int or not 1 <= accepted <= self.max_rows or self.state_pos+accepted > 126:
            raise ValueError('Invalid accepted prefix')
        if type(pending_token) is not int or pending_token < 0:
            raise ValueError('Invalid pending token')
        lines = tuple(lines)
        if not lines or any(not isinstance(line, LineUpdate) for line in lines):
            raise ValueError('Invalid commit plan')
        if len({line.address for line in lines}) != len(lines):
            raise ValueError('Duplicate line')
        for line in lines:
            if type(line.address) is not int or line.address < 0 or line.address % 64 or line.address+64 > self.port.capacity:
                raise ValueError('Invalid aligned address')
            if type(line.mask) is not int or not 0 < line.mask < (1 << 64) or len(line.data) != 64:
                raise ValueError('Invalid line payload/mask')
        self.plan = (accepted, pending_token, lines)
        self.state = 'DECIDED'

    def commit(self, identity):
        if identity != self.identity or self.state != 'DECIDED':
            raise ValueError('Duplicate, stale or undecided commit')
        accepted, pending, lines = self.plan
        self.state = 'COMMITTING'
        try:
            self.port.drain()
            # Capture all baselines before the first write. Preserve bytes
            # outside each mask; caller owns entire lines until completion.
            updates = []
            for line in lines:
                old = bytes(self.port.read(line.address, 64))
                if len(old) != 64:
                    raise IOError('Short baseline read')
                data = bytearray(old)
                for lane in range(64):
                    if line.mask & (1 << lane):
                        data[lane] = line.data[lane]
                updates.append((line.address, bytes(data)))
            for address, data in updates:
                self.port.write(address, data)
            self.port.drain()
            digest = hashlib.sha256()
            for address, data in updates:
                actual = bytes(self.port.read(address, 64))
                if actual != data:
                    raise IOError('Commit readback differs')
                digest.update(address.to_bytes(8, 'little'))
                digest.update(actual)
            # This is a host completion record, never a hardware mailbox flag.
            self.commit_record = {'request': identity.request, 'epoch': identity.epoch,
                'round': identity.round_id, 'program_hash': identity.program_hash,
                'layout_hash': identity.layout_hash,
                'state_pos': self.state_pos+accepted, 'accepted_input_len': accepted,
                'pending_token': pending, 'line_count': len(lines),
                'payload_bytes': sum(line.mask.bit_count() for line in lines),
                'aligned_write_bytes': 64*len(lines), 'readback_sha256': digest.hexdigest()}
            self.state_pos += accepted
            self.state = 'COMMITTED'
            return dict(self.commit_record)
        except Exception:
            self.state = 'QUARANTINED'
            self.commit_record = None
            raise

    def cancel(self, identity):
        if identity != self.identity or self.state not in ('VERIFY_DONE', 'DECIDED'):
            raise ValueError('Cannot cancel active or completed transaction')
        self.state = 'CANCELLED'
