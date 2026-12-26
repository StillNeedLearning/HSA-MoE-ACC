#include <algorithm>
// Module-level driver for the real B instance. All addresses count 32-bit words.
#include "Vhsa_tmem.h"
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <random>
#include <string>

using U = uint32_t;
static Vhsa_tmem d;
static U cycles=0;
static std::array<U,32768> ref;
static void check(bool ok,const char* what) {
    if (!ok) { std::fprintf(stderr,"FAIL cycle %u: %s\n",cycles,what); std::exit(1); }
}
static void eq(U got,U want,const char* what) {
    if(got!=want) std::fprintf(stderr,"got %08x expected %08x\n",got,want);
    check(got==want,what);
}
static void clear() {
    d.dm_wen=d.v_wen=d.mx_wen=0;
    d.mx_ren=d.dm_ren=d.va_ren=d.vb_ren=d.q_ren=d.q2_ren=d.q3_ren=0;
    d.dm_rben=d.va_rben=d.vb_rben=d.mx_rben=d.q_rben=d.q2_rben=0;
    d.v_ren=0;
}
static std::FILE* open_trace() {
    const char *p=std::getenv("TMEM_AB_TRACE");
    if(!p || !p[0]) return nullptr;
    auto f=std::fopen(p,"ab"); check(f!=nullptr,"trace open");return f;
}
static std::FILE* tr=nullptr;
static U ctl() {
    return d.vpu_gnt | (d.mxu_gnt<<1) | (d.quant_gnt<<2) | (d.mx_lost<<3) | (d.v_rhold<<4);
}
static void log_after_edge(U before) {
    if(!tr) return;
    U words[52]={cycles,before,ctl(),d.q3_rdata};
    for(int k=0;k<8;++k) {
        words[4+k]=d.va_rdata[k]; words[12+k]=d.vb_rdata[k];words[20+k]=d.q_rdata[k];
        words[28+k]=d.q2_rdata[k];words[36+k]=d.dm_rdata[k];words[44+k]=d.mx_rdata[k];
    }
    check(std::fwrite(words,sizeof(U),52,tr)==52,"trace write");
}

static void tick() {
    d.clk=d.clk_f=0; d.eval();
    U prev=ctl(); d.clk=d.clk_f=1; d.eval();
    d.clk=d.clk_f=0; d.eval(); ++cycles; log_after_edge(prev);
}
static void drain() {clear(); tick(); tick(); tick();}
static void reset() {clear(); d.rst=1; tick(); tick(); d.rst=0; tick();}
#define READPORT(P) static void P##read(U a,U mask=1){ \
    d.P##_ren=mask; d.P##_rben=0; \
    for(U i=0;i<8;i++){ U b=(a+i)&7; d.P##_raddr[i]=a+i; \
        if((mask>>i)&1){d.P##_rben |= 1u<<b; d.P##_rbad[b]=a+i;} } }
READPORT(dm)
READPORT(va)
READPORT(vb)
READPORT(q)
READPORT(q2)
READPORT(mx)
#define WRITEPORT(P) static void P##write(U a,U value,U mask=1){ \
    d.P##_wen=mask; for(U i=0;i<8;i++){ d.P##_waddr[i]=a+i; d.P##_wdata[i]=value+i;} }
WRITEPORT(dm)
WRITEPORT(v)
WRITEPORT(mx)
static void verify_all() {
    for (int a=32760;a>=0;a-=8) {
        clear(); dmread(a,255); tick();
        for(int i=0;i<8;i++)eq(d.dm_rdata[i],ref[a+i],"full readback");
    }
}
static void fill() {
    for(U a=0;a<32768;a+=8) {
        clear(); dmwrite(a,0,255);
        for(U i=0;i<8;i++)d.dm_wdata[i]=ref[a+i]=~(a+i);
        tick();
    }
    drain(); verify_all();
    clear(); dmread(32767); tick(); eq(d.dm_rdata[0],ref[32767],"masked high tail");
    std::puts("PASS all 32768 words / last address / masked tail");
}
static void writers() {
    clear(); dmwrite(0,10); vwrite(17,30); mxwrite(34,50); d.eval();
    check(d.vpu_gnt && d.mxu_gnt,"disjoint grants"); tick();
    ref[0]=10;ref[17]=30;ref[34]=50;
    clear(); dmwrite(32,51); vwrite(40,60,3); mxwrite(49,70); d.eval();
    check(!d.vpu_gnt && d.mxu_gnt,"rejected VPU reserves no bank"); tick();
    ref[32]=51;ref[49]=70;
    clear(); dmread(40,3); tick();
    eq(d.dm_rdata[0],ref[40],"no partial write 0");eq(d.dm_rdata[1],ref[41],"no partial write 1");
    clear(); vwrite(40,60,3); mxwrite(56,80); d.eval();
    check(d.vpu_gnt && !d.mxu_gnt,"VPU before MXU");tick();ref[40]=60;ref[41]=61;
    clear();mxwrite(56,80);d.eval();check(d.mxu_gnt,"MXU retry");tick();ref[56]=80;
    clear();mxwrite(0,91,3);d.mx_waddr[0]=205;d.mx_waddr[1]=302;tick();
    ref[205]=91;ref[302]=92; drain();
    mxread(0,3);d.mx_raddr[0]=302; d.mx_raddr[1]=205;
    d.mx_rben=0x60;d.mx_rbad[6]=302;d.mx_rbad[5]=205;tick();
    eq(d.mx_rdata[0],92,"scatter lane 0");eq(d.mx_rdata[1],91,"scatter lane 1");
    clear(); dmwrite(101,0x12340000,0x95);tick();
    for(int i=0;i<8;i++)if((0x95>>i)&1)ref[101+i]=0x12340000+i;
    drain();dmread(101,255);tick();
    for(int i=0;i<8;i++) eq(d.dm_rdata[i],ref[101+i],"masked rotated write");
    clear();dmread(117,0x85);tick();
    for(int i=0;i<8;i++)eq(d.dm_rdata[i],ref[((0x85>>i)&1?117:101)+i],"masked return hold");
    std::puts("PASS write priority / no partial group / scatter / rotated masks");
}
static void raw() {
    // Spec 4.4: client-side read request reaches TMEM one edge after logical issue.
    clear();dmwrite(200,101);tick(); // logical read 0 issued alongside first write
    clear();dmwrite(200,102);dmread(200);tick();eq(d.dm_rdata[0],ref[200],"logical same cycle old");
    clear();dmread(200);tick();eq(d.dm_rdata[0],101,"first landing bypass");
    clear();dmread(200);tick();eq(d.dm_rdata[0],102,"second landing bypass");ref[200]=102;
    clear();dmwrite(200,103);tick();drain();eq(d.dm_rdata[0],102,"hold across later write");
    ref[200]=103;
    std::puts("PASS IQ=1 client-aligned RAW / WAW / held value");
}
static void replay() {
    clear();d.v_ren=1;varead(288);dmread(288);vbread(304);d.eval();
    check(!d.v_rhold,"same word share");tick();
    eq(d.va_rdata[0],ref[288],"VA same");eq(d.vb_rdata[0],ref[304],"VB opposite side");
    clear();d.v_ren=1;varead(296);dmread(288);d.eval();check(!d.v_rhold,"different subbanks");tick();
    eq(d.va_rdata[0],ref[296],"VA other subbank");
    clear();d.v_ren=1;varead(304);vbread(305);dmread(288);vwrite(450,999);d.eval();
    check(d.v_rhold && d.vpu_gnt,"VA lost but WBUF granted");tick();ref[450]=999;
    for(int i=0;i<32;i++) {
        clear();dmread(288);d.eval();check(d.v_rhold,"VA still lost");tick();
        eq(d.vb_rdata[0],ref[305],"VB retained");
    }
    clear(); d.eval();check(!d.v_rhold,"VA replay wins");tick();
    eq(d.va_rdata[0],ref[304],"VA saved address");eq(d.vb_rdata[0],ref[305],"VB pair");
    clear();dmwrite(288,400);tick();dmwrite(288,401);tick();ref[288]=401;
    clear();d.v_ren=1;varead(301);vbread(304);d.eval();check(d.v_rhold,"VB write collision");tick();
    clear();d.eval();check(d.v_rhold,"VB second collision");tick();
    clear();d.eval();check(!d.v_rhold,"VB retry");tick();
    eq(d.va_rdata[0],ref[301],"VA retained");eq(d.vb_rdata[0],ref[304],"VB recovered");
    clear();dmread(288);mxread(304);mxwrite(501,555);d.eval();
    check(d.mx_lost && d.mxu_gnt,"MXU loss independent of accepted write");tick();ref[501]=555;
    clear();dmread(288);mxwrite(502,556);d.eval();
    check(d.mx_lost && !d.mxu_gnt,"MXU replay still blocked");tick();
    clear();mxwrite(502,556);d.eval();check(!d.mx_lost && !d.mxu_gnt,"MXU successful replay edge");tick();
    eq(d.mx_rdata[0],ref[304],"MXU replay data");
    d.eval();check(d.mxu_gnt,"MXU drain after replay");tick();ref[502]=556;drain();
    std::puts("PASS VA/VB alternating loss / retained pair / MXU replay");
}
static void quant() {
    clear();qread(640);q2read(641);d.q3_ren=1;d.q3_raddr=642;dmread(720);
    for(int i=0;i<1024;i++){ d.eval();check(!d.quant_gnt,"DMA blocks Q3");tick(); }
    dmread(0,0);d.eval();check(d.quant_gnt,"Q group resumes");tick();
    eq(d.q_rdata[0],ref[640],"Q");eq(d.q2_rdata[0],ref[641],"Q2");eq(d.q3_rdata,ref[642],"Q3");
    clear();qread(640);q2read(641);d.q3_ren=1;d.q3_raddr=656;d.eval();
    check(!d.quant_gnt,"Q and Q3 contend");tick();
    d.eval();check(d.quant_gnt,"saved Q3 allows Q");tick();
    eq(d.q_rdata[0],ref[640],"Q after Q3");eq(d.q3_rdata,ref[656],"saved Q3");
    clear();dmwrite(672,0xbeef);tick();clear();tick();clear();q2read(640);qread(643);d.eval();
    check(!d.quant_gnt,"Q2 conflict before grant");tick();
    d.eval();check(d.quant_gnt,"Q2 retry");tick();ref[672]=0xbeef;
    eq(d.q2_rdata[0],ref[640],"Q2 after write");eq(d.q_rdata[0],ref[643],"Q after write");
    clear();qread(640);dmread(656);d.eval();check(!d.quant_gnt,"Q cannot take DMA's port");tick();
    dmread(0,0);d.eval();check(d.quant_gnt,"Q ready");tick();eq(d.q_rdata[0],ref[640],"Q after DMA");
    std::puts("PASS Q/Q2/Q3 group / 1024-cycle DMA hold / Q3 same-RAM progress");
}
// Separate arbitration oracle: accumulate *only* the banks of admitted writers.
static void random_test() {
    std::mt19937 rng(20261218);
    struct Tx { U a=0,m=0,x=0; };
    Tx batch[3];
    U accepted_words=0, denied=0, vr=0, mr=0, stalls=0;
    for(U t=0;t<2052;t++) {
        clear();
        for(auto& w:batch) if(!w.m && t<2048) {
            w.a=rng()%32761; w.m=1+rng()%255; w.x=rng();
        }
        dmwrite(batch[0].a,batch[0].x,batch[0].m);
        vwrite(batch[1].a,batch[1].x,batch[1].m);
        mxwrite(batch[2].a,batch[2].x,batch[2].m);
        d.eval();
        U used=0;
        for(int p=0;p<3;p++) {
            auto& w=batch[p];
            U banks=0;
            for(U i=0;i<8;i++) if((w.m>>i)&1) banks|=1u<<((w.a+i)%8);
            bool admit=(banks&used)==0;
            if(p) check(admit==bool(p==1?d.vpu_gnt:d.mxu_gnt),"random write grants");
            if(!admit){++denied;continue;}
            used|=banks;
            for(U i=0;i<8;i++) if((w.m>>i)&1){ref[w.a+i]=w.x+i;++accepted_words;}
            w.m=0;
        }
        tick();
    }
    for(const auto& w:batch)check(!w.m,"pending writer");
    drain();verify_all();
    std::printf("PASS 2048 randomized write rounds / %u admitted words / %u denied groups / full readback\n",accepted_words,denied);
    // New reads launch together. A stalled QUANT repeats identical inputs.
    // VPU and MXU let memory replay from the saved address and mask.
    for(int t=0;t<1024;t++) {
        U base=(rng()%2000)*16,va=base+16,vb=base+32,ma=base+48;
        U qa=base+64, qb=base+80, qc=base+96+(rng()%8);
        U mask=1+rng()%255;
        bool v=false,m=false,q=false;
        for(int step=0;step<16 && !(v&&m&&q);step++) {
            clear();
            if(!step){dmread(base,255);varead(va,mask);vbread(vb,mask);mxread(ma,mask);d.v_ren=1;}
            if(!q){qread(qa,mask);q2read(qb,mask);d.q3_ren=1;d.q3_raddr=qc;}
            d.eval();
            if(!v) {v=!d.v_rhold;vr+=!v;}
            if(!m) {m=!d.mx_lost;mr+=!m;}
            if(!q) {q=d.quant_gnt;stalls+=!q;}
            tick();
            if(!step) for(U i=0;i<8;i++)eq(d.dm_rdata[i],ref[base+i],"DMA priority");
            for(U i=0;i<8;i++)if((mask>>i)&1) {
                if(v){eq(d.va_rdata[i],ref[va+i],"VA paired");eq(d.vb_rdata[i],ref[vb+i],"VB paired");}
                if(m)eq(d.mx_rdata[i],ref[ma+i],"MXU replay");
                if(q){eq(d.q_rdata[i],ref[qa+i],"Q result");eq(d.q2_rdata[i],ref[qb+i],"Q2 result");}
            }
            if(q)eq(d.q3_rdata,ref[qc],"Q3 survives replay");
        }
        check(v&&m&&q,"read progress watchdog");
    }
    std::printf("PASS 1024 concurrent read rounds / VA+VB holds %u / MXU losses %u / QUANT stalls %u\n",vr,mr,stalls);
}
static void reset_cases() {
    clear();dmread(0);varead(16);d.v_ren=1;d.eval();check(d.v_rhold,"setup replay");tick();reset();
    check(!d.v_rhold,"reset clears replay");
    clear();qread(16);d.q3_ren=1;d.q3_raddr=32;d.eval();check(!d.quant_gnt,"setup Q3 buffer");tick();reset();
    clear();qread(4);d.q3_ren=1;d.q3_raddr=7;d.eval();check(d.quant_gnt,"Q3 restart");tick();
    eq(d.q3_rdata,ref[7],"Q3 stale after reset");
    clear();dmwrite(300,0xaa);tick();clear();dmwrite(301,0xbb);tick();reset();ref[300]=0xaa;
    clear();dmread(300,3);tick();
    eq(d.dm_rdata[0],ref[300],"landing write at reset");eq(d.dm_rdata[1],ref[301],"cancel IQ write");
    std::puts("PASS reset during VPU replay / Q3 buffered / IQ vs pending write");
}
static void long_write() {
    // DMA occupies bank 0. VPU holds a two-word group; MXU can use bank 1.
    for(U i=0;i<1024;i++) {
        clear();dmwrite(800,i);vwrite(808,12345,3);mxwrite(817,5000+i);
        d.eval();check(!d.vpu_gnt && d.mxu_gnt,"long write backpressure");tick();
        ref[800]=i;ref[817]=5000+i;
    }
    clear();vwrite(808,12345,3);d.eval();check(d.vpu_gnt,"held VPU accepted");tick();
    ref[808]=12345;ref[809]=12346;drain();
    dmread(808,3);tick();eq(d.dm_rdata[0],ref[808],"held VPU 0");eq(d.dm_rdata[1],ref[809],"held VPU 1");
    std::puts("PASS 1024-cycle VPU write hold / MXU progress / release");
}
// Same extra directed workload for both B implementations. No writes during a pending read.
// Force VA loss while VB wins; on the next edge the still-driven VB must not block Q2.
// Drive the mirror case via a landing write against VB; the retained VA must not block Q.
static void pair_test() {
    fill();
    U rounds=0;
    for (U b=0;b<8;++b) for (U s=0;s<2;++s) for (U len: {1u, 3u, 17u, 128u}) {
        U a=4096+b+8*s, va=a+16, vb=a+32, q2=a+48, q=a+64;
        clear();d.v_ren=1;varead(va);vbread(vb);dmread(a);q2read(q2);d.eval();
        check(d.v_rhold&&!d.quant_gnt,"VA loses, VB wins against Q2");tick();
        eq(d.vb_rdata[0],ref[vb],"retained VB");
        for(U j=0;j<len;j++){
            clear();d.v_ren=1;varead(va);vbread(vb);dmread(a);q2read(q2);
            d.eval();check(d.v_rhold&&d.quant_gnt,"frozen VB must release Q2");tick();
            eq(d.q2_rdata[0],ref[q2],"Q2 during VA hold");eq(d.vb_rdata[0],ref[vb],"held VB");
        }
        clear();d.v_ren=1;varead(va);vbread(vb);q2read(q2);d.eval();
        check(!d.v_rhold && d.quant_gnt,"VA finally wins");tick();
        eq(d.va_rdata[0],ref[va],"released VA");eq(d.vb_rdata[0],ref[vb],"paired VB");
        // Two writes to the same bank/sub-bank, different word than VB.
        clear();dmwrite(a,10000+rounds);tick();dmwrite(a,20000+rounds);tick();ref[a]=20000+rounds;
        clear();d.v_ren=1;varead(va);vbread(vb);qread(q);d.eval();
        check(d.v_rhold&&!d.quant_gnt,"VB loses, VA wins against Q");tick();
        eq(d.va_rdata[0],ref[va],"retained VA");
        d.eval();check(d.v_rhold&&d.quant_gnt,"frozen VA must release Q");tick();
        eq(d.q_rdata[0],ref[q],"Q during VB hold");eq(d.va_rdata[0],ref[va],"held VA");
        d.eval();check(!d.v_rhold&&d.quant_gnt,"VB finally wins");tick();
        eq(d.vb_rdata[0],ref[vb],"released VB");
        clear();d.v_ren=1;varead(q);vbread(q2);d.eval();check(!d.v_rhold,"new pair allowed");tick();
        eq(d.va_rdata[0],ref[q],"next VA");eq(d.vb_rdata[0],ref[q2],"next VB");
        ++rounds;
    }
    drain();verify_all();
    std::printf("PASS pair test: %u rounds, both directions, %u cycles including fill/readback\n",rounds,cycles);
}

static void qpar_test() {
    fill();
    U n=0,denied=0,shared=0,blocked_retry=0;
    const U offset[]={0u,8u,16u,16384u};
    // Same first bank in every stream. Add 8 to flip sub-bank, or 16 / 16384
    // to keep the sub-bank but change the row. Exercise wrapped lanes and tails.
    for(U j=0;j<16;++j) for(U mask:{1u,0x80u,0x55u,0xffu})
    for(U vm:{0u,0x55u,0xaau,0xffu}) for(U x:offset) for(U y:offset) {
        U a=2048+j, b=4096+j;
        clear(); d.v_ren=1;varead(a,vm);vbread(b,vm);qread(a+x,mask);q2read(b+y,mask);
        bool block=(vm&mask) && (x>=16 || y>=16);
        if(!block && (vm&mask) && (x==0 || y==0)) ++shared;
        d.eval();check(!d.v_rhold && bool(d.quant_gnt)==!block,"new group grant");tick();
        for(U k=0;k<8;++k) if(vm&(1u<<k)){
            eq(d.va_rdata[k],ref[a+k],"va");eq(d.vb_rdata[k],ref[b+k],"vb");
        }
        if(block) {
            ++denied;clear();qread(a+x,mask);q2read(b+y,mask);
            d.eval();check(d.quant_gnt,"group retry");tick();
        }
        for(U k=0;k<8;++k) if(mask&(1u<<k)){
            eq(d.q_rdata[k],ref[a+x+k],"q");eq(d.q2_rdata[k],ref[b+y+k],"q2");
        }
        ++n;
    }
    // Note the fresh VPU pins disappear before replay. A held read must
    // still exclude a different word of the same physical RAM.
    for(U j=0;j<16;++j) for(U x:offset) for(U side=0;side<2;++side) {
        U a=8192+j, v=a+16;
        if(side){clear();dmwrite(a,0xa000u+n);tick();clear();tick();ref[a]=0xa000u+n;}
        clear();d.v_ren=1;
        if(side){vbread(v);varead(v+1);}else{dmread(a);varead(v);vbread(v+1);}
        d.eval();check(d.v_rhold,"prepare replay");tick();
        clear();if(side)q2read(v+x);else qread(v+x);
        d.eval();check(!d.v_rhold && bool(d.quant_gnt)==(x<16),"replay select");tick();
        eq(side?d.vb_rdata[0]:d.va_rdata[0],ref[v],"replayed word");
        if(x>=16){++blocked_retry;d.eval();check(d.quant_gnt,"release replay");tick();}
        eq(side?d.q2_rdata[0]:d.q_rdata[0],ref[v+x],"quant read after replay");
        ++n;
    }
    // Pending write to Q2's own word. VB wants a different row, loses
    // to the landing write, Q2 must see bypass data even with a VB conflict.
    for(U j=0;j<16;++j){
        U a=12000+j;
        clear();dmwrite(a,0xc000u+j);tick();clear();tick();ref[a]=0xc000u+j;
        clear();d.v_ren=1;vbread(a+16);q2read(a);d.eval();
        check(d.quant_gnt && d.v_rhold,"write side bypass");tick();
        eq(d.q2_rdata[0],ref[a],"q2 bypass");
        clear();d.eval();check(!d.v_rhold,"vb recovers");tick();
        eq(d.vb_rdata[0],ref[a+16],"vb retry data");++n;
    }
    // Q3 and VPU may both hit the shared B side. Q3 is captured once,
    // then Q/Q2 consume as a group on a later grant.
    for(U j=0;j<16;++j) {
        U a=14000+j;
        clear();d.v_ren=1;vbread(a);q2read(a+16);qread(a+32);d.q3_ren=1;d.q3_raddr=a+48;
        d.eval();check(!d.quant_gnt,"Q3 saved while both sides conflict");tick();
        clear();q2read(a+16);qread(a+32);d.q3_ren=1;d.q3_raddr=a+48;
        d.eval();check(d.quant_gnt,"saved Q3 grant");tick();
        eq(d.q3_rdata,ref[a+48],"Q3 saved");eq(d.q_rdata[0],ref[a+32],"Q with Q3");
        eq(d.q2_rdata[0],ref[a+16],"Q2 with Q3");++n;
    }
    drain();verify_all();
    check(n==4256 && denied==1728 && blocked_retry==64 && shared==432,"coverage counts");
    std::printf("PASS QUANT parallel: %u cases, %u new rejects, %u share cases, %u replay rejects, %u cycles\n",n,denied,shared,blocked_retry,cycles);
}

// All masks and all eight rotations on each continuous write port.
// Read the complete address space before switching ports. Each of the
// 2048 writes per port has a private 16-word slot, including the wrap.
static void wbank_test() {
    fill();
    U active=0;
    for(U p=0;p<2;p++) {
        for(U slot=0;slot<2048;slot++) {
            const U off=slot&7, mask=slot>>3, a=16*slot+off;
            clear();
            if(p) vwrite(a,0,mask); else dmwrite(a,0,mask);
            for(U i=0;i<8;i++) {
                U x=(p*16384+8*slot+i+1)*0x9e3779b9u;
                if(p) d.v_wdata[i]=x; else d.dm_wdata[i]=x;
                if((mask>>i)&1) {check(x!=ref[a+i],"distinct test payload");ref[a+i]=x;active++;}
            }
            d.eval(); check(!p || d.vpu_gnt,"VPU denied without competition"); tick();
        }
        drain(); verify_all();
    }
    eq(active,16384,"active mask count");
    // One shared bank suffices to deny a whole VPU group. Observe the old
    // values before retry, including the lanes that did not conflict.
    for(U off=0;off<8;off++) {
        U a=96+off, b=512+((off+1)&7);
        clear(); dmwrite(b,9000+off); vwrite(a,7000+off,0x83); d.eval();
        check(!d.vpu_gnt,"group should lose");tick();ref[b]=9000+off;
        drain();dmread(a,255);tick();
        for(U i=0;i<8;i++)eq(d.dm_rdata[i],ref[a+i],"denied write leaked");
        clear();vwrite(a,7000+off,0x83);d.eval();check(d.vpu_gnt,"retry denied");tick();
        for(U i=0;i<8;i++)if((0x83>>i)&1)ref[a+i]=7000+off+i;
        drain();dmread(a,255);tick();
        for(U i=0;i<8;i++)eq(d.dm_rdata[i],ref[a+i],"retry mismatch");
    }
    verify_all();
    std::printf("PASS WBANK: 4096 masks/rotations, %u active lanes, 8 denied/retried, %u cycles\n",active,cycles);
}

// Check all 16 Q/Q2 words at every edge, including masked, waiting and
// empty cycles. Requests under backpressure stay stable until acceptance.
static void qrot_test() {
    fill();
    U last[2][8]={}, accepted=0, denied=0, idle=0;
    auto step = [&](U a,U b,U m,U n,bool grant) {
        d.eval(); check(bool(d.quant_gnt)==grant,"QROT group grant");
        tick();
        for(U i=0;i<8;i++) {
            if(grant && (m>>i & 1)) last[0][i]=ref[a+i];
            if(grant && (n>>i & 1)) last[1][i]=ref[b+i];
            eq(d.q_rdata[i],last[0][i],"Q held or new data");
            eq(d.q2_rdata[i],last[1][i],"Q2 held or new data");
        }
        if(!grant) denied++;
        else if(m||n) accepted++;
        else idle++;
    };
    clear();qread(640,255);q2read(960,255);step(640,960,255,255,true);
    U cases=0;
    for(U r=0;r<8;r++) for(U s=0;s<8;s++) for(U mask=0;mask<256;mask++) {
        const U a=2048+32*(mask%32)+r, b=8192+32*(mask%32)+s;
        const U m=mask,n=((mask*157+91)&255);
        // Block one side with an older VPU read priority. On the other
        // side, a physically available word must never leak to the client.
        const bool use_a=m && (!n || (mask&1));
        const U wait=(mask==127 && r==0 && s==7) ? 1024 : 1+mask%3;
        for(U t=0;t<wait;t++) {
            clear();qread(a,m);q2read(b,n);d.v_ren=1;
            if(use_a) varead(a+16,m); else vbread(b+16,n);
            d.eval();check(!d.v_rhold,"VPU blocker must win");
            step(a,b,m,n,false);
        }
        clear();qread(a,m);q2read(b,n);step(a,b,m,n,true);
        // Back-to-back valid requests with different rotations, plus a
        // cycle of changing inactive address pins with both masks clear.
        U c=12288+((r+5)&7),e=16384+((s+3)&7);
        clear();qread(c,255^m);q2read(e,255^n);step(c,e,255^m,255^n,true);
        clear();qread(a+3,0);q2read(b+5,0);step(a+3,b+5,0,0,true);
        cases++;
    }
    for(U j=0;j<8;j++) {
        const U a=24000+j,b=26000+((j+3)&7);
        // Q3 is fetched on a blocked edge and reused on the next edge.
        for(U t=0;t<2;t++) {
            clear();qread(a,0x55);q2read(b,0x8a);d.q3_ren=1;d.q3_raddr=a+16;
            step(a,b,0x55,0x8a,t!=0);
        }
        eq(d.q3_rdata,ref[a+16],"Q3 held across group wait");
    }
    check(cases==16384 && accepted==32777 && idle==16384,"QROT coverage");
    std::printf("PASS QROT: %u combinations, %u accepted, %u denied, %u idle, %u cycles\n",
                cases,accepted,denied,idle,cycles);
}

// Two independent B-side replays are aged in the original B design.
// DMA delays both. When it leaves, the older wins, ties go to VA.
// A Q request competes at the same bank and must not consume a stale result.
static void age_test() {
    fill();
    U rounds=0,older_mx=0,older_va=0,ties=0;
    for(U j=0;j<16;j++) for(U order=0;order<3;order++)
    for(U span:{1u,2u,9u,128u,1024u}) {
        U a=8192+j,ma=a+16,va=a+32,q=a+48,q2=a+64;
        auto present_q=[&](){qread(q);q2read(q2);};
        clear();dmread(a);present_q();
        if(order!=1)mxread(ma);
        if(order!=0){d.v_ren=1;varead(va);}
        d.eval();check(!d.quant_gnt && bool(d.mx_lost)==(order!=1)
            && bool(d.v_rhold)==(order!=0),"first loss");tick();
        eq(d.dm_rdata[0],ref[a],"DMA first");
        for(U k=0;k<span;k++) {
            clear();dmread(a);present_q();
            if(!k && order==0){d.v_ren=1;varead(va);}
            if(!k && order==1)mxread(ma);
            d.eval();check(!d.quant_gnt && d.mx_lost && d.v_rhold,"both wait behind DMA");tick();
            eq(d.dm_rdata[0],ref[a],"DMA occupies shared row");
        }
        clear();present_q();d.eval();
        check(!d.quant_gnt && bool(d.mx_lost)==(order!=0)
              && bool(d.v_rhold)==(order==0),"age order on DMA release");
        tick();
        if(order==0){eq(d.mx_rdata[0],ref[ma],"older MXU");older_mx++;}
        else {eq(d.va_rdata[0],ref[va],"VA first");if(order==1)older_va++;else ties++;}
        clear();present_q();d.eval();
        check(!d.quant_gnt && !d.mx_lost && !d.v_rhold,"second replay");tick();
        eq(d.mx_rdata[0],ref[ma],"MXU delivered");eq(d.va_rdata[0],ref[va],"VA delivered");
        clear();present_q();d.eval();check(d.quant_gnt,"quant resumes");tick();
        eq(d.q_rdata[0],ref[q],"Q delivered");eq(d.q2_rdata[0],ref[q2],"Q2 delivered");
        rounds++;
    }
    check(older_mx==80 && older_va==80 && ties==80,"age coverage");
    drain();verify_all();
    std::printf("PASS AGE: %u cases, %u MXU older, %u VA older, %u ties, %u cycles\n",
                rounds,older_mx,older_va,ties,cycles);
}

// Every mask x rotation on each modified port. Use full-width payloads so
// the bank selector is exercised on every byte. Other ports stay idle.
static void share_test(){
    std::mt19937 gen(0x5a1ce);
    for(U a=0;a<32768;a+=8) {
        clear();dmwrite(a,0,255);
        for(U i=0;i<8;i++) d.dm_wdata[i]=ref[a+i]=gen();
        tick();
    }
    drain();verify_all();
    U cases=0,held_checks=0;
    for(U p=0;p<5;p++) {
        U want[8]={};
        auto step=[&](U a,U mask) {
            clear();
            switch(p){
                case 0:dmread(a,mask);break;
                case 1:qread(a,mask);break;
                case 2:d.v_ren=1;varead(a,mask);break;
                case 3:d.v_ren=1;vbread(a,mask);break;
                default:q2read(a,mask);
            }
            d.eval();check(!d.v_rhold && d.quant_gnt && !d.mx_lost,"isolated read progress");
            tick();
            for(U i=0;i<8;i++) {
                if(mask>>i & 1)want[i]=ref[a+i];else held_checks++;
                U got=p==0?d.dm_rdata[i]:p==1?d.q_rdata[i]:p==2?d.va_rdata[i]:p==3?d.vb_rdata[i]:d.q2_rdata[i];
                if(got!=want[i]) std::fprintf(stderr,"port=%u address=%u mask=%02x lane=%u\n",p,a,mask,i);
                eq(got,want[i],"shared cyclic read and held data");
            }
        };
        step(24+p,255);
        for(U m=0;m<256;m++) for(U s=0;s<8;s++){
            U a=512+16*m+s+8*(m%2);
            step(a,m);step(a+8196,255^m);step(a+7,0);cases++;
        }
        step(32767,1);step(0,0);
    }
    check(cases==10240 && held_checks==163915,"share coverage");
    drain();verify_all();
    std::printf("PASS RSHARE: %u combinations, %u held lane checks, %u cycles\n",cases,held_checks,cycles);
}

// Same stalled QUANT request across a Q3 capture and two DMA conflicts.
// The final grant coincides with a Q2 masked write landing. Check held
// values on denied cycles and on all inactive lanes of the final cycle.
static void fold_test() {
    fill();
    U n=0, stalls=0, land=0;
    U qexp[8], q2exp[8];
    clear(); qread(1024,255); q2read(1536,255); d.eval();
    check(d.quant_gnt,"fold warmup"); tick();
    for (U i=0;i<8;i++) { qexp[i]=ref[1024+i]; q2exp[i]=ref[1536+i]; }
    auto check_held=[&](){
        for (U i=0;i<8;i++) {
            eq(d.q_rdata[i],qexp[i],"fold Q value");
            eq(d.q2_rdata[i],q2exp[i],"fold Q2 value");
        }
    };
    check_held();
    for(U mask=1; mask<256; mask++) for(U r=0;r<8;r++) {
        U lane=0;
        while(!(mask&(1u<<lane))) ++lane;
        U a=4096+16*mask+r, b=16384+16*mask+((r+3)&7);
        U guest=a+lane+128, payload=0xab000000u+n*16;
        auto quant=[&](){
            qread(a,mask); q2read(b,mask); d.q3_ren=1; d.q3_raddr=guest;
        };
        clear(); quant(); d.v_ren=1; vbread(b+32,mask); d.eval();
        check(!d.quant_gnt && !d.v_rhold,"fold first denial"); tick(); stalls++;
        eq(d.q3_rdata,ref[guest],"fold guest capture"); check_held();
        for(U k=0;k<2;k++){
            clear(); quant(); U x=a+lane+16*(1+k); dmread(x);
            if(!k) dmwrite(b,payload,mask);
            d.eval(); check(!d.quant_gnt,"fold DMA block"); tick(); stalls++;
            eq(d.dm_rdata[0],ref[x],"fold DMA read"); eq(d.q3_rdata,ref[guest],"fold guest saved");check_held();
        }
        clear();quant();d.eval();check(d.quant_gnt,"fold grant on landing");tick();
        for(U i=0;i<8;i++) if(mask&(1u<<i)){
            qexp[i]=ref[a+i];
            q2exp[i]=ref[b+i]=payload+i; land++;
        }
        eq(d.q3_rdata,ref[guest],"fold deliver guest");check_held();n++;
    }
    drain();check_held();verify_all();
    check(n==2040 && stalls==6120 && land==8192,"fold counters");
    std::printf("PASS FOLD: %u groups, %u denials, %u bypass lane checks, %u cycles\n",n,stalls,land,cycles);
}

static void scatter_test(){
    fill();
    U denied=0,active=0,seen[8][8]={};
    // All 8! lane-to-bank permutations. Each accepted group is observed
    // through the landing bypass before any later group can hide mistakes.
    std::array<U,8> perm={0,1,2,3,4,5,6,7};
    U t=0;
    do {
        U mask=(t<256)?t:255;
        U row=(t*173u)&4095u, a[8],v[8];
        auto present=[&](){
            clear();d.mx_wen=mask;
            for(U l=0;l<8;l++){
                a[l]=8*((row+239*l)&4095)+perm[l];
                v[l]=(t*8+l+1)*0x9e3779b9u;
                d.mx_waddr[l]=a[l];d.mx_wdata[l]=v[l];
            }
        };
        auto observe=[&](){
            clear();d.mx_ren=d.mx_rben=255;
            for(U l=0;l<8;l++){d.mx_raddr[l]=a[l];d.mx_rbad[perm[l]]=a[l];}
            d.eval();check(!d.mx_lost,"uncontested scatter read lost");tick();
            for(U l=0;l<8;l++)eq(d.mx_rdata[l],ref[a[l]],"scatter data mismatch");
        };
        present();
        if(mask && (t%16==3)){
            U k=0;while(!((mask>>k)&1)) k++;
            U b=a[k]^16384u;
            if(t&16) vwrite(b,~v[k]);else dmwrite(b,~v[k]);
            d.eval();check(!d.mxu_gnt,"failed to deny whole group");tick();
            ref[b]=~v[k];denied++;clear();tick();observe();present();
        }
        d.eval();check(d.mxu_gnt,"missing mx grant");tick();
        for(U l=0;l<8;l++)if((mask>>l)&1){ref[a[l]]=v[l];active++;seen[l][perm[l]]++;}
        clear();tick();observe();t++;
    }while(std::next_permutation(perm.begin(),perm.end()));
    for(auto &r:seen)for(auto n:r)check(n>0,"uncovered lane/bank");
    drain();verify_all();
    check(t==40320 && denied==2520,"permutation count");
    std::printf("PASS MXHIT: %u permutations, %u active, %u denials, %u cycles\n",t,active,denied,cycles);
}

// Synthetic data-path test. Count logical rotation transitions, not power.
static void q2ce_test(){
    fill();
    U held[8]={},old_rot=0,always_rot=0,n=0,good=0,bad=0;
    U old_toggle[4]={},candidate_toggle[4]={},steps[4]={};
    auto sample=[&](U b,U mask,bool expected,U phase){
        d.eval();
        check(bool(d.quant_gnt)==expected,"q2ce unexpected grant");
        tick();
        for(U k=0;k<8;k++){
            if(expected && ((mask>>k)&1)) held[k]=ref[b+k];
            eq(d.q2_rdata[k],held[k],"q2ce unaccepted data leaked");
        }
        U r=b&7;
        if(phase<4){
            if(mask && expected)old_toggle[phase]+=__builtin_popcount(old_rot^r);
            candidate_toggle[phase]+=__builtin_popcount(always_rot^r);
            steps[phase]++;
        }
        if(mask && expected)old_rot=r;
        always_rot=r;
        if(mask){if(expected)good++;else bad++;}
        n++;
    };
    clear();q2read(8192,255);sample(8192,255,true,4);
    for(U i=0;i<2048;i++){
        U m=1+(i%255),b=8192+16*(i%256)+((i*5)&7),a=4096+(i&7);
        // Q2 inactive while Q changes, alternating stable and noisy bus.
        for(U t=0;t<4;t++) {
            clear();qread(a,255);
            U idle=(i&1)?(7200+((i+t*3)&7)):7200;
            q2read(idle,0);sample(idle,0,true,(i&1)?1:0);
        }
        // Q2 is physically available but Q is blocked by VA, or Q2 by VB.
        // Keep all active request lanes stable through denial.
        for(U t=0;t<(i==1023?1024:2);t++){
            clear();qread(a,255);q2read(b,m);d.v_ren=1;
            if(i&1)varead(a+16,255);else vbread(b+16,m);
            sample(b,m,false,2);
        }
        clear();qread(a,255);q2read(b,m);sample(b,m,true,3);
        clear();q2read(b+5,255^m);sample(b+5,255^m,true,3);
    }
    for(U k=0;k<4;k++) std::printf("PASS ROT_PROXY phase=%u samples=%u grant_only=%u unconditional=%u\n",
                                        k,steps[k],old_toggle[k],candidate_toggle[k]);
    check(n==17407 && bad==5118 && good==4089,"q2ce counts");
    std::printf("PASS Q2CE: %u samples, %u active grants, %u denied, %u cycles\n",n,good,bad,cycles);
}

static void low_window() {
    for(U i=0;i<2048;i+=8){
        clear(); qread(22532+i,255); d.eval();check(d.quant_gnt,"PC12 Q");tick();
        for(U k=0;k<8;k++)eq(d.q_rdata[k],ref[22532+i+k],"PC12");
    }
    for(U i=0;i<6144;i+=8){
        clear(); mxwrite(24580+i,0x20000000+i,255);d.eval();check(d.mxu_gnt,"PC13");tick();
        for(U k=0;k<8;k++)ref[24580+i+k]=0x20000000+i+k;
    }
    drain();
    for(U i=0;i<2048;i+=8){
        clear(); d.v_ren=1;varead(24580+i,255);vbread(28676+i,255);
        d.eval();check(!d.v_rhold,"PC14 grant");tick();
        for(U k=0;k<8;k++){
            eq(d.va_rdata[k],ref[24580+i+k],"PC14 A");
            eq(d.vb_rdata[k],ref[28676+i+k],"PC14 B");
        }
    }
    for(U i=0;i<2048;i+=8){
        clear();vwrite(22532+i,0x30000000+i,255);d.eval();check(d.vpu_gnt,"PC14 write");tick();
        for(U k=0;k<8;k++)ref[22532+i+k]=0x30000000+i+k;
    }
    drain();
    for(U pc=15;pc<=16;pc++)for(U i=0;i<2048;i+=8){
        clear();dmread(22532+i,255);tick();
        for(U k=0;k<8;k++)eq(d.dm_rdata[k],0x30000000+i+k,"dual ST");
    }
    verify_all();
    std::puts("PASS PC12-16 local reuse: Q=2048, MXU=6144, VA+VB=4096, VPU=2048, DMA=4096 words");
}
static void high_window(U base){
    // Second half of each row is written. First half seeded by fill().
    for(U row=0;row<4;row++)for(U i=0;i<64;i+=8){
        clear();d.v_ren=1;varead(2816+64*row+i,255);vbread(3072+64*row+i,255);
        d.eval();check(!d.v_rhold,"PC2689 ports");tick();
        for(U k=0;k<8;k++){
            eq(d.va_rdata[k],ref[2816+64*row+i+k],"PC2689 A");
            eq(d.vb_rdata[k],ref[3072+64*row+i+k],"PC2689 B");
        }
    }
    for(U row=0;row<4;row++)for(U i=0;i<64;i+=8){
        U a=base+row*129+64+i, v=0x51000000+row*64+i;
        clear();vwrite(a,v,255);d.eval();check(d.vpu_gnt,"PC2689 write");tick();
        for(U k=0;k<8;k++)ref[a+k]=v+k;
    }
    drain();
    for(U row=0;row<4;row++)for(U i=0;i<128;i+=8){
        U a=base+row*129+i, b=22790+i;
        clear();qread(a,255);q2read(b,255);d.eval();check(d.quant_gnt,"PC2738");tick();
        for(U k=0;k<8;k++){
            U want=i<64 ? ~(a+k) : 0x51000000+row*64+i-64+k;
            eq(d.q_rdata[k],want,"PC2738 Q");eq(d.q2_rdata[k],~(b+k),"PC2738 Q2");
        }
    }
    for(U row=0;row<3;row++){
        U pad=base+row*129+128;clear();dmread(pad);tick();
        eq(d.dm_rdata[0],~pad,"gap word");
    }
    verify_all();
    std::printf("PASS local PC2689/2738: base=%u last=%u stride=129, 256 VPU writes, 512 Q and 512 Q2 reads, 3 gaps intact\n",base,base+514);
}
static void windows_test(){
    fill(); low_window();
    fill(); high_window(32251);
    fill(); high_window(32253);
    std::printf("PASS windows finished, %u cycles incl reset, initialization and full readback\n",cycles);
}

static void protocol_test(){
    fill();
    U accepted=0,denied=0;
    auto request=[](U a,U b,U c){
        clear();qread(a);q2read(b);d.q3_ren=1;d.q3_raddr=c;
    };
    auto consume=[&](U a,U b,U c){
        d.eval();check(d.quant_gnt,"expected accepted Q/Q2/Q3");tick();
        eq(d.q_rdata[0],ref[a],"wrong Q word");
        eq(d.q2_rdata[0],ref[b],"wrong Q2 word");
        eq(d.q3_rdata,ref[c],"wrong Q3 tag");
        accepted++;
    };
    auto stall=[&](){d.eval();check(!d.quant_gnt,"premature consumption");tick();denied++;};
    // A Q3 fetch precedes Q from a different row of the same physical bank.
    // DMA then accesses the same bank while the Q3 response must remain intact.
    request(64,97,80);stall();
    for(U i=0;i<1024;i++){
        request(64,97,80);dmread(4096+16*i);stall();
        eq(d.dm_rdata[0],ref[4096+16*i],"DMA data during Q wait");
    }
    request(64,97,80);consume(64,97,80);
    // Immediate link to a new transaction after the pending one.
    for(U i=0;i<256;i++){
        U a=1024+16*i,b=8193+16*i,c=16386+16*i;
        request(a,b,c);consume(a,b,c);
    }
    // Save Q3, then exercise a QUANT group blocked by the VPU B operand.
    for(U i=0;i<128;i++){
        U a=1024+16*i,b=8193+16*i,c=16386+16*i;
        for(U j=0;j<3;j++){
            request(a,b,c);d.v_ren=1;vbread(b+4096);stall();
            eq(d.vb_rdata[0],ref[b+4096],"VB data during Q2 wait");
        }
        request(a,b,c);consume(a,b,c);
    }
    // An in-flight saved Q3 cannot leak across reset.
    request(64,97,80);stall();reset();
    request(128,145,162);consume(128,145,162);
    check(accepted==386 && denied==1410,"protocol transaction counts");
    std::printf("PASS protocol %u grants, %u waits, 256 back-to-back, reset, %u cycles\n",accepted,denied,cycles);
}

// Only run in the SYNTHESIS-preprocessed simulation, without $fatal.
// Invalid traffic must never index an aliased live word or grant a partial write.
static void range_mask_test(){
    fill();
    clear(); dmread(23); tick(); eq(d.dm_rdata[0],ref[23],"DMA sentinel");
    clear(); dmread(32768); tick(); eq(d.dm_rdata[0],ref[23],"DMA alias read");
    clear(); mxread(54); tick(); eq(d.mx_rdata[0],ref[54],"MXU sentinel");
    clear(); mxread(0x80000001U); tick(); eq(d.mx_rdata[0],ref[54],"MXU high-bit alias");
    clear(); vwrite(32767,99,3); d.eval(); check(!d.vpu_gnt,"partial tail grant"); tick();
    clear(); dmwrite(32768,123); tick();
    clear(); mxwrite(0x80000001U,124); d.eval(); check(!d.mxu_gnt,"high-bit write grant"); tick();
    clear(); qread(7); q2read(32768); d.eval(); check(!d.quant_gnt,"invalid Q2 grant"); tick();
    drain(); verify_all();
    clear(); qread(7); q2read(31); d.eval(); check(d.quant_gnt,"recovery grant"); tick();
    eq(d.q_rdata[0],ref[7],"recovery Q");eq(d.q2_rdata[0],ref[31],"recovery Q2");
    std::puts("PASS range-mask 6 invalid groups, 32768 words preserved and legal grant restored");
}

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    const std::string mode = argc>1 ? argv[1] : "";
    if(mode!="badread" && mode!="badwrite" && mode!="highbit")tr=open_trace();
    reset();
    if(mode=="range-mask"){range_mask_test();d.final();return 0;}
    if(mode=="protocol"){protocol_test();d.final();return 0;}
    if(mode=="windows"){windows_test();d.final();return 0;}
    if(mode=="scatter"){scatter_test();d.final();return 0;}
    if(mode=="q2ce"){q2ce_test();d.final();return 0;}
    if(argc>1 && std::string(argv[1])=="fold"){fold_test();d.final();return 0;}
    if(argc>1 && std::string(argv[1])=="pair"){pair_test();d.final();return 0;}
    if(argc>1 && std::string(argv[1])=="wbank"){wbank_test();d.final();return 0;}
    if(argc>1 && std::string(argv[1])=="share"){share_test();d.final();return 0;}
    if(argc>1 && std::string(argv[1])=="age"){age_test();d.final();return 0;}
    if(argc>1 && std::string(argv[1])=="qrot"){qrot_test();d.final();return 0;}
    if(argc>1 && std::string(argv[1])=="qpar"){qpar_test();d.final();return 0;}
    if(argc>1) {
        std::string mode(argv[1]);
        if(mode=="badread")dmread(32768);
        else if(mode=="badwrite")vwrite(32767,99,3);
        else if(mode=="highbit")mxread(0x80000001U);
        else if(mode=="q3-change") {
            clear(); qread(64); q2read(97); d.q3_ren=1; d.q3_raddr=80;
            d.eval(); check(!d.quant_gnt,"expected saved Q3 before address change"); tick();
            d.q3_raddr=96;  // Violate FRZ-005 on the grant edge.
        }
        else return 2;
        tick();return 3;
    }
    fill();writers();raw();replay();quant();long_write();reset_cases();drain();verify_all();random_test();
    std::printf("PASS B TMEM module run (%u cycles)\n",cycles);d.final();return 0;
}
