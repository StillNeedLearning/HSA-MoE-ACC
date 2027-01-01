"""LFM3 multi-token functional ISA kernel, built on the immutable team adapter.

Dense projections/FFN/head run M=R; causal attention/state updates remain per-row.
This first kernel overwrites speculative state. Caller checkpoints/restores it;
it is not yet the device-side shadow/partial-commit protocol.
"""

from dataclasses import replace
import hashlib
import numpy as np


class RowsKernel:
    def __init__(self, target, max_rows=4):
        self.t = target
        self.a, self.u = target.a, target.u
        if max_rows not in (2, 4):
            raise ValueError("max_rows must be 2 or 4")
        self.max_rows = max_rows
        self.io = {}
        cursor = target.B.aligned(target.image.nbytes)
        h, v = self.a.hidden, target.image.spec.vocab
        for name, width in (("x", h), ("cos", 64), ("sin", 64),
                            ("slide_cos", 64), ("slide_sin", 64),
                            ("mask", target.image.cap), ("logits", v)):
            self.io[name] = cursor
            cursor = target.B.aligned(cursor + 4 * max_rows * width)
        self.cfg = replace(target.cfg, ACT_ROWS=max(target.cfg.ACT_ROWS, max_rows),
                           DRAM_BYTES=target.B.aligned(cursor, 4096))
        self.programs = {}
        self.compile_metrics = {}
        self.step = self._kernel()

    def _kernel(self):
        u, a = self.u, self.a
        ol, q, base = u.ol, u.q, u.base

        def conv(x, lw, p0, R):
            taps = ol.load(lw.taps)
            h, K = a.hidden, a.conv_k
            E = ol.zeros([K - 1 + R, h])
            for j in range(1, min(K, p0 + 1)):
                ol.load(lw.state[1 + (p0 - j) % K, :], out=E[K - 1 - j, :])
            xs = ol.quantize(q.rmsnorm(x, ol.load(lw.g_in), a.eps))
            bx = E[K - 1:K - 1 + R, :]
            bx.set(ol.dot(xs, lw.win[:h, :]) * ol.dot(xs, lw.win[2 * h:3 * h, :]))
            y = ol.empty([R, h])
            for r in range(R):
                acc = bx[r:r + 1, :] * taps[K - 1:K, :]
                for j in range(1, min(K - 1, p0 + r) + 1):
                    acc = acc + E[K - 1 + r - j:K + r - j, :] * taps[K - 1 - j:K - j, :]
                y[r:r + 1, :].set(acc)
            # Read old history before overwriting any shared ring slots.
            for r in range(R):
                for row in base._ring_rows(K, p0 + r)[1]:
                    ol.store(lw.state[row:row + 1, :], bx[r:r + 1, :])
            del bx, E, acc, taps
            gated = y * ol.dot(xs, lw.win[h:2 * h, :])
            del y, xs
            return ol.all_gather(ol.dot(ol.all_gather(gated), lw.wout))

        def attention(x, lw, c, s, masks, p0, R):
            kv, d, G = lw.kv, a.head_dim, a.n_q // a.n_kv
            xs = ol.quantize(q.rmsnorm(x, ol.load(lw.g_in), a.eps))
            k, v = ol.dot(xs, lw.wk), ol.dot(xs, lw.wv)
            gate = q.sigmoid(ol.dot(xs, lw.wgate))
            qn, kn = ol.load(lw.qn), ol.load(lw.kn)
            heads = list(kv.owned_heads(a.n_kv))
            queries = [ol.dot(xs, lw.wq[j * G * d:(j + 1) * G * d, :])
                       for j in range(len(heads))]
            output = ol.empty([R, a.n_q * d])
            for r in range(R):
                pos = p0 + r
                kh = q._rope_padded(q._norm_heads(k[r:r + 1, :].reshape(len(heads), d), kn, a.eps), c[r], s[r])
                vh = v[r:r + 1, :].reshape(len(heads), d)
                for j, head in enumerate(heads):
                    ol.kv_append(kv, head, pos, kh[j:j + 1, :], None)
                groups = {}

                def query(j, g0, g1):
                    def emit():
                        if j not in groups:
                            ol.kv_append(kv, heads[j], pos, None, vh[j:j + 1, :])
                            groups[j] = q._rope_padded(q._norm_heads(
                                queries[j][r:r + 1, :].reshape(G, d), qn, a.eps), c[r], s[r])
                        tile = groups.pop(j) if g1 == G else groups[j]
                        return tile[g0:g1, :]
                    return emit

                parts = [(j, g0, min(G, g0 + 2)) for j in range(len(heads)) for g0 in range(0, G, 2)]
                seq = pos + 1
                if lw.sliding and pos >= a.window:
                    lo = pos + 1 - a.window
                    items = []
                    for start in range(lo // 128 * 128, pos + 1, 128):
                        n = min(128, pos + 1 - start)
                        mask = masks[r, start:start + n] if start < lo else None
                        items.append((start, n, mask))
                    seq = u.Blocks(items)
                outs = q._attend_heads([query(*p) for p in parts], kv, [heads[j] for j, _, _ in parts],
                                       seq, 128, ol.LOG2E / np.sqrt(d), depth=q.ATTN_DEPTH, ahead=2)
                dest = output[r:r + 1, :].reshape(a.n_q, d)
                for (j, g0, g1), (acc, norm) in zip(parts, outs):
                    r0, r1 = j * G + g0, j * G + g1
                    dest[r0:r1, :].set((acc / norm[:, None]) * gate[r, r0:r1][:, None])
            del queries, k, v, gate, qn, kn, kh, vh, outs, dest, acc, norm, groups
            return ol.all_gather(ol.dot(ol.all_gather(output), lw.wo))

        @ol.jit
        def rows(m, p0, R):
            x = ol.load(m.rx)
            full_c, full_s = ol.load(m.rc), ol.load(m.rs)
            slide_c, slide_s = ol.load(m.rsc), ol.load(m.rss)
            for first, unit, reps in m.plan:
                for it in ol.range(reps):
                    for e in range(len(unit)):
                        lw = m.layer(first + e, it)
                        if lw.kind == "conv":
                            y = conv(x, lw, p0, R)
                        else:
                            c, s = (slide_c, slide_s) if lw.sliding else (full_c, full_s)
                            y = attention(x, lw, c, s, m.rmasks, p0, R)
                        x.set(x + q.rmsnorm(y, ol.load(lw.g_operator_out), a.eps))
                        del y
                        xs = ol.quantize(q.rmsnorm(x, ol.load(lw.g_post), a.eps))
                        z = q.swiglu_down(xs, lw.wg, lw.wu, lw.wd, loop=True)
                        x.set(x + q.rmsnorm(z, ol.load(lw.g_ffn_out), a.eps))
                        del xs, z
            q._lm_head_rows(x, m, m.spec, list(range(R)))
        return rows

    def compile(self, position, R):
        if R not in (1, 2, 4) or R > self.max_rows:
            raise ValueError("Unsupported row count")
        q = self.u.q
        m = self.t.image.descriptors(0)
        for name, key, width in (("rx", "x", self.a.hidden), ("rc", "cos", 64), ("rs", "sin", 64),
                                  ("rsc", "slide_cos", 64), ("rss", "slide_sin", 64),
                                  ("rmasks", "mask", self.t.image.cap),
                                  ("logitsr", "logits", self.t.image.spec.vocab)):
            setattr(m, name, q._tdesc(self.io[key], (R, width)))
        builder = self.u.trace_fit(self.step, self.cfg, 0,
                                  lambda: {"m": m, "p0": position, "R": R})
        program = builder.finish()
        self.compile_metrics[(position, R)] = {"instructions": len(program),
                                               "tmem_peak_words": builder.tmem_peak,
                                               "tmem_capacity_words": self.cfg.TMEM_WORDS,
                                               "act_rows": self.cfg.ACT_ROWS}
        return program

    def prepare(self, tokens, position):
        """Prepare the exact program/memory for ISA or external RTL execution."""
        from opentpu.isasim import Machine
        R = len(tokens)
        if position != self.t.position or position + R > min(self.t.image.cap, 127):
            raise ValueError("Wrong starting position or position budget")
        key = (position, R)
        if key not in self.programs:
            self.programs[key] = self.compile(position, R)
        program = self.programs[key]
        if len(program) > 4096:
            raise ValueError(f"Multirow program exceeds IMEM: {len(program)}")
        machine = Machine(self.cfg, [[]], [self.t.dram])
        dram = machine.slices[0].dram
        values = {"x": np.array([self.t.embedding[t] for t in tokens]),
                  "cos": [], "sin": [], "slide_cos": [], "slide_sin": [], "mask": []}
        for r in range(R):
            pos = position + r
            for prefix, sliding in (("", False), ("slide_", True)):
                c, s = self.t.B.rope_rows(self.a, pos, sliding)
                values[prefix + "cos"].append(c)
                values[prefix + "sin"].append(s)
            mask = np.full(self.t.image.cap, -np.inf, np.float32)
            mask[max(0, pos + 1 - self.a.window):pos + 1] = np.inf
            values["mask"].append(mask)
        for name, value in values.items():
            raw = np.ascontiguousarray(value, np.float32).view(np.uint8).reshape(-1)
            dram[self.io[name]:self.io[name] + len(raw)] = raw
        return program, machine

    def execute(self, tokens, position):
        R=len(tokens)
        program,machine=self.prepare(tokens,position)
        dram=machine.slices[0].dram
        counters = self.t.B.instrument_matrix_reads(self.t.image, machine.slices[0])
        machine.load([program]).run()
        addr = self.io["logits"]
        logits = dram[addr:addr + 4 * R * self.t.image.spec.vocab].copy().view("<f4").reshape(R, -1)
        logits = logits[:, :len(self.t.output_ids)]
        if not np.isfinite(logits).all():
            raise ValueError("Nonfinite multirow logits")
        hashes = [hashlib.sha256(row.tobytes()).hexdigest() for row in logits]
        state = self.t.B.state_sha(self.t.image, dram)
        from .state_commit import capture_prefixes
        prefixes = capture_prefixes(self.t, dram, position, R)
        return {"logits": logits, "logits_sha256": hashes, "state_sha256": state,
                "mm_read_bytes": dict(counters), "instructions": len(program),
                "dynamic_instructions": int(machine.slices[0].icount), "rows": R,
                "prefix_states": prefixes, "base_position": position,
                "base_state_sha256": self.t.state_digest(), "committed": False}
