"""Exact WG1 INT8-KV/FP32-convolution prefix publication for functional ISA.

Produces byte-precise copy descriptors suitable for a future PS/DMA adapter.
Copies run synchronously on CPU: no AXI atomicity/coherency guarantee is implied.
Only committed state regions are touched; rejected bytes remain unchanged.
"""
import hashlib
import numpy as np


def row_ranges(target, pos):
    image, a = target.image, target.a
    if image.cfg.WG != 1 or a.head_dim != 128 or image.cfg.D != 128:
        raise ValueError('Prefix publication currently requires WG1/D128/head128')
    if not 0 <= pos < min(image.cap, 127):
        raise ValueError('Position outside supported nonwrapping KV range')
    ranges = []
    for layer, kind in enumerate(image.spec.kinds):
        offsets = image.layouts[image.lf[layer]].lofs[kind]
        base = image._off(layer).const
        if kind == 'conv':
            for slot in target.u.base._ring_rows(a.conv_k, pos)[1]:
                ranges.append((base + offsets['state'] + slot * image.h_loc * 4,
                               image.h_loc * 4, 'conv'))
        else:
            # V is dim-major within tiles: preserve the adjacent token bytes.
            from opentpu.compiler import vt_tile
            tb = vt_tile(image.cap)
            tile, col = divmod(pos, tb)
            for head in offsets['kv']:
                ranges.extend([(base + head['k'] + pos * 128, 128, 'k'),
                               (base + head['ks'] + pos * 4, 4, 'ks'),
                               (base + head['vs'] + pos * 4, 4, 'vs')])
                for dim in range(128):
                    ranges.append((base + head['vt'] + tile * 128 * tb + dim * tb + col, 1, 'v'))
    return ranges


def capture_prefixes(target, verified_dram, position, rows):
    if rows not in (1, 2, 4) or rows > target.a.conv_k:
        raise ValueError('Unsupported prefix group')
    # Full snapshots are used only to compute reference digests. Commit payloads
    # contain touched byte ranges, not a full state copy for every prefix.
    regions = [(addr, target.dram[addr:addr+size].copy())
               for addr, size in target.B.state_regions(target.image)]
    patches = []
    seen = set()
    prefixes = []
    for row in range(rows):
        for addr, size, kind in row_ranges(target, position + row):
            # The contract forbids overwritten bytes within one Verify group.
            span = set(range(addr, addr+size))
            if seen.intersection(span):
                raise ValueError('Verify rows overlap state slots; use a different shadow layout')
            seen.update(span)
            data = verified_dram[addr:addr+size].copy()
            patches.append((addr, data, kind))
            for base, old in regions:
                if base <= addr and addr+size <= base+len(old):
                    old[addr-base:addr-base+size] = data
                    break
            else:
                raise ValueError('Patch is outside committed state regions')
        digest = hashlib.sha256()
        for _, data in regions:
            digest.update(data)
        prefixes.append({'patches': tuple(patches), 'state_sha256': digest.hexdigest(),
                         'copied_bytes': sum(len(data) for _, data, _ in patches)})
    return prefixes


def publish_prefix(target, result, inputs, accepted):
    if result.get('committed') or result['base_position'] != target.position:
        raise ValueError('Stale or duplicate Verify result')
    if target.state_digest() != result['base_state_sha256']:
        raise ValueError('Committed state changed after Verify')
    if type(accepted) is not int or not 1 <= accepted <= result['rows']:
        raise ValueError('Invalid accepted input prefix')
    prefix = result['prefix_states'][accepted-1]
    # Validate every destination before modifying any state byte.
    for addr, data, _ in prefix['patches']:
        if addr < 0 or addr + len(data) > len(target.dram):
            raise ValueError('Publication outside DRAM')
    for addr, data, _ in prefix['patches']:
        target.dram[addr:addr+len(data)] = data
    if target.state_digest() != prefix['state_sha256']:
        raise AssertionError('Published state digest mismatch')
    ids = target.output_ids
    for row in range(accepted):
        scores = result['logits'][row]
        decision = min(ids[i] for i in np.flatnonzero(scores == scores.max()))
        target.records.append({'position': target.position, 'input_token': inputs[row],
                               'decision': decision, 'logits_sha256': result['logits_sha256'][row],
                               'state_sha256': result['prefix_states'][row]['state_sha256'],
                               'source': 'multirow-prefix-publication'})
        target.position += 1
    result['committed'] = True
    return {'copied_bytes': prefix['copied_bytes'], 'copy_descriptors': len(prefix['patches']),
            'commit_replay_rows': 0}
