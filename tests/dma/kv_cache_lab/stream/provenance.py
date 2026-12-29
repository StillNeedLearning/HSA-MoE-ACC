"""Show which files come from the checked-out upstream RTL and what changed.

Verify the exact allowed differences for each experimental copy. This is a
local identity check, not a signature or a proof of equivalence.
"""
from common import *
from qst import QUANT
from native import NATIVE,transformed
from dma_lesson import DMA
from hashlib import sha256
import argparse

UP=QUANT.parents[1]
COPIES=('top/otpu_pkg.sv','vpu/otpu_fp.sv','vpu/otpu_fpipe.sv','tech/generic/otpu_tech_ram.sv',
        'tech/generic/otpu_tech_dsp.sv','mem/otpu_axi_rs.sv','mem/otpu_tmem.sv',
        'mem/otpu_actram.sv','mxu/otpu_mxu.sv')

def originals():
    return [UP/name for name in COPIES]+[DMA,QUANT,NATIVE]

def mxu_text(s, generate=False):
    preamble = [
        '// Simulation copy of FeSens/openTPU at d84db55712aba0d40811d7762cb052f05d55b7e5.',
        '// Modified for Vivado/XSim 2024.2: use ref_bk for function-result indexing,',
        '// use posedge always for the simulation-initialized oracle counters,',
        '// and ignore an indeterminate format exponent only in unused pipeline bubbles.',
        '// bench.sv independently requires wk=16 on all 1024 active stages of each case.',
    ]
    need(all(line.startswith('//')for line in preamble) and
         'd84db55712aba0d40811d7762cb052f05d55b7e5' in preamble[0],'missing MXU provenance')
    patches=[
      ('if (!rst && rst_seen && fp_pow2m(act_scale[j*64 +: 32], wk)',
       'if (!rst && rst_seen && (m0.v || !$isunknown(wk)) && fp_pow2m(act_scale[j*64 +: 32], wk)',1),
      ('bk_ad(rq_ad, rq_en)[b]','ref_bk[b]',2),
      ('  always_ff @(posedge clk) begin\n    done <= 1\'b0;\n    pf_u <= 1\'b0;',
       '  always @(posedge clk) begin\n    done <= 1\'b0;\n    pf_u <= 1\'b0;',1)]
    for src,dst,n in patches:
        need(s.count(src)==n,'upstream MXU text changed: '+src)
        s=s.replace(src,dst)
    # The temporary indexed value must be declared next to the checker.
    key='      wire [TLANES-1:0][31:0] ref_bk = bk_ad(rq_ad,rq_en);\n'
    if generate:
        anchor = "    always @(posedge clk)\n      if (!rst && rst_seen) begin\n        if (push && tq_n"
        need(s.count(anchor)==1,'MXU checker moved')
        return '\n'.join(preamble)+'\n'+s.replace(anchor,key+anchor)
    original=read(LAB/'rtl/otpu_mxu.sv')
    need(original.count(key)==1 and original.index(key)<original.index('ref_bk[b]') and
         original[original.index(key)-18:original.index(key)].endswith('ifndef SYNTHESIS\n'),
         'unexpected location for MXU compatibility wire')
    need('\n'.join(preamble)+'\n'+s==original.replace(key,''),'unexpected MXU difference')
    return original

def rows():
    for p in originals():
        code=read(p)
        local=LAB/'rtl'/p.name
        place='copy'
        if p==NATIVE:
            # Hash the exact normalized scratch source used at compile time.
            body=transformed()
            kind='three declaration moves plus simulation checker keyword'
            place='native.py temporary'
        elif p in (QUANT,DMA):
            kind='upstream file'
            local=p
            place='upstream'
        elif p.name=='otpu_mxu.sv':
            mxu_text(code)
            kind='index wire plus posedge keyword and idle-X guard'
        else:
            need(local.read_bytes()==p.read_bytes(),'local RTL copy changed: '+p.name)
            kind='byte-identical'
        used=digest(local) if p!=NATIVE else sha256(body.encode('utf-8')).hexdigest()
        yield dict(source=p.relative_to(UP).as_posix(),compiled_from=place,change=kind,
                   upstream_sha256=digest(p),tested_sha256=used)

def check(verify=True):
    data=list(rows())
    need(len(data)==12 and sum(x['tested_sha256']==x['upstream_sha256'] for x in data)==10,
         'upstream identity coverage')
    report(SAVED/'rtl_sources.csv',data,verify)
    print('PASS: 12 upstream sources, including 10 unchanged and 2 specific XSim adaptations.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write',action='store_true')
    args=parser.parse_args()
    check(not args.write)
