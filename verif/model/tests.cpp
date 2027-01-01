#include "model.hpp"
#include "fabrics.hpp"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <initializer_list>
using namespace quartet;

static unsigned checks;
#define EQ(x,y) do { auto observed=(x); auto want=(y); ++checks; if (U(observed)!=U(want)) { \
    std::fprintf(stderr,"line %d %s: %x expected %x\n",__LINE__,#x,U(observed),U(want)); std::exit(1); } } while(0)
static q_input wr(W a,W v,B j=0) { return {0,a,v,1,1,j,0}; }
static q_input rd(W a,B j=0) { return {0,a,0,1,0,j,0}; }
static q_input pins(W v) { return {v,0,0,0,0,0,0}; }
struct Rig:Model {
    Cluster &a=c[0];
    Thread &r=a.t[0];
    Unit &u=a.lu[0];
    explicit Rig(unsigned n=1):Model(n) {}
    void prog(std::initializer_list<W> words,unsigned t=0,unsigned j=0) {
        std::copy(words.begin(),words.end(),c[j].prog.begin()+256*t);
    }
    void until(U target) {
        if (time>target) { std::fprintf(stderr,"past target %u at %u\n",target,time); std::exit(1); }
        while (time!=target) step();
    }
    void start(std::initializer_list<W> words) {
        prog(words);
        step(wr(0x600,1));
        until(4);
    }
    q_output slot(q_input in={}) {
        until((time+3)&~3u);
        return step(in);
    }
};

static void alu() {
    // All fn values, flags and operand aliases, ignored bits.
    Rig m;
    auto &r=m.r;
    m.start({0x10ff,0x117f,0x1201,0x3070,0x3041,0x3042,0x3044,0x3043,
             0x3045,0x3046,0x3047,0x3048,0x3049,0x300a,0x304d,
             0x20fe,0x210f,0xd010,0xd100,0x34ce,0x300f,0x0401,0xa180,0x00ff});
    auto expect=[&](W v,bool z=false,bool n=false) {
        m.slot(); EQ(r.r[0],v); EQ(r.z,z); EQ(r.n,n);
    };
    expect(255); expect(32767); expect(32767);
    expect(0x8000,false,true); expect(32767); expect(1); expect(0,true);
    expect(1); expect(0xfffe,false,true); expect(2); expect(0,true);
    expect(1,true); expect(256,true); expect(1); expect(1,true);
    expect(65535,false,true); expect(15); expect(15,false,true); expect(15,true);
    r.r[3]=0xabcd; expect(15,true); EQ(r.r[2],0xcd);
    expect(0xf000,true);
    for (int i=0;i<2;i++) {
        m.slot(wr(0x607,8)); EQ(m.a.err,8);
    }
    m.slot(wr(0x607,8)); EQ(m.a.err,0); EQ(r.pc,24);
    Rig b;
    b.start({0x10ff,0xd0ff,0x11ff,0xd1ff,0x300a,0x20ff,0x3006,0x3007});
    b.slot(); b.slot(); EQ(b.r.z,1);
    b.slot(); b.slot(); EQ(b.r.n,0); EQ(b.r.z,0);
    b.slot(); EQ(b.r.r[0],0); EQ(b.r.z,1);
    b.slot(); b.slot(); EQ(b.r.r[0],0xfffe);
    b.slot(); EQ(b.r.r[0],0x7fff);
}
static void jumps() {
    for (unsigned cond=0;cond<7;cond++) for (unsigned state=0;state<2;state++) {
        Rig m;
        m.start({W(0x4003|(cond<<9))});
        m.r.z=m.r.n=state;
        m.r.deadline=state?4:5;
        m.step();
        bool take=cond==0 || (cond%2==1)==bool(state);
        EQ(m.r.pc,take?3:1);
    }
    Rig m;
    m.start({0x1002,0x5000,0xea02,0x41fd,0x4f40});
    for (W p:{1,1,2,4,3,0}) { m.slot(); EQ(m.r.pc,p); }
    EQ(m.r.r[5],3); EQ(m.r.r[0],0); EQ(m.r.z,0);
    Rig b;
    b.start({0x41ff});
    b.a.prog[1023]=0xe001;
    b.slot(); EQ(b.r.pc,1023);
    b.slot(); EQ(b.r.r[0],0); EQ(b.r.pc,0);
    Rig h;
    h.time=0xfffa;
    h.prog({0x300b,0x320c,0x340c},3);
    h.a.run=8;
    h.until(0x10008);
    EQ(h.a.t[3].r[0],0xffff); EQ(h.a.t[3].r[1],0); EQ(h.a.t[3].r[2],1);
    h.time=0xffffffff;
    h.step(); EQ(h.time,0);
}
static void execution() {
    Rig m;
    for (int i=0;i<4;i++) m.prog({0x2001,0x2001},i);
    m.step(wr(0x600,15)); m.until(3);
    for (auto &t:m.a.t) EQ(t.r[0],0);
    m.step(); EQ(m.a.t[3].r[0],1);
    m.step(wr(0x600,0)); EQ(m.r.r[0],1); EQ(m.r.pc,0);
    m.step(wr(0x600,15)); // gap in c5 kills c5,6,7
    m.until(8); EQ(m.a.t[1].r[0],0); EQ(m.a.t[2].r[0],0); EQ(m.a.t[3].r[0],1);
    m.step(); EQ(m.r.r[0],2); m.step(); EQ(m.a.t[1].r[0],1);
    Rig w;
    w.start({0x9080,0x91a0,0x92c0,0xf801,0xfd02});
    w.r.n=true; w.r.deadline=20;
    w.slot(); EQ(w.r.pc,0); EQ(w.r.n,1);
    w.slot(pins(1)); EQ(w.r.pc,1); EQ(w.r.n,0); EQ(w.r.z,0);
    w.slot(); EQ(w.r.z,1); EQ(w.r.pc,2);
    w.slot(); EQ(w.r.pc,2);
    w.slot(); EQ(w.r.pc,3); EQ(w.r.z,1);
    w.r.r[7]=0xffff;
    w.slot(wr(0x605,3)); EQ(w.r.pc,3); EQ(w.r.r[7],65535);
    w.slot(wr(0x605,1)); EQ(w.r.pc,4); EQ(w.r.r[7],1); EQ(w.a.flags,3);
    w.slot(); EQ(w.r.r[7],2); EQ(w.a.flags,1);
}
static void timed() {
    Rig m;
    m.start({0x100b,0xa080,0x80e0,0xa000,0x8160,0x82e0,0x83e0,0xa100});
    m.slot(); m.slot(); EQ(m.r.deadline,19);
    m.slot(); EQ(m.r.pending.valid,1); EQ(m.level,0);
    m.slot(); EQ(m.r.pc,3);
    m.until(19); EQ(m.level,0); EQ(m.step().level,1);
    m.slot(); EQ(m.r.deadline,30);
    m.slot(); EQ(m.r.pending.pin,1);
    m.slot(); EQ(m.a.err,2); EQ(m.r.pending.pin,2);
    m.until(31); EQ(m.level,5); EQ(m.enable,5);
    m.slot(); EQ(m.level,13); EQ(m.a.err,3);
    m.slot(); EQ(m.r.deadline,11);
    for (W drop:{0xa100,0xa080}) {
        Rig b;
        b.start({0x80e0,drop}); b.r.deadline=50;
        b.slot(); b.slot(); EQ(b.a.err,2); EQ(b.r.pending.valid,0);
    }
    Rig a;
    a.start({0x80e0,0x8140,0x82e0,0xa080});
    a.r.deadline=12;
    a.slot(); a.slot(); EQ(a.r.pending.valid,1);
    a.slot(); EQ(a.level,5); EQ(a.a.err,0);
    Rig b;
    b.start({0x60f7,0x81f2}); b.r.r[6]=0xc000; b.r.deadline=8;
    b.slot(); EQ(b.r.r[6],0x8000); EQ(b.enable,0);
    b.slot(); EQ(b.level,3); EQ(b.enable,3); EQ(b.a.err,0);
    Rig s;
    s.start({0x80e0}); s.r.deadline=0x8004;
    s.slot(); EQ(s.r.pending.valid,1);
    s.step(wr(0x600,0)); EQ(s.r.pending.valid,0); EQ(s.r.deadline,0x8004);
    Rig z;
    z.time=65530; z.a.run=1; z.prog({0x80e0,0xa000}); z.r.deadline=1;
    z.until(65537); EQ(z.level,0); EQ(z.step().level,1);
}
static void matrix() {
    Rig m;
    m.start({0x63b2,0x7110,0x70a7,0x6400,0x85d5,0x8680,0xc1ec,0xc1ed,0x6d10});
    m.r.r[6]=0xf001;
    m.slot(); EQ(m.level,11); EQ(m.enable,15); EQ(m.r.r[6],16);
    m.slot(pins(9)); EQ(m.r.r[7],0x9000);
    m.slot(pins(1)); EQ(m.r.r[7],0x2001); EQ(m.level,139);
    m.slot(); EQ(m.r.r[6],8); EQ(m.enable,159);
    m.slot(); EQ(m.level,139); EQ(m.enable,191);
    m.slot(); EQ(m.level,203); EQ(m.enable,191);
    m.r.r[0]=0xff55; m.slot(); EQ(m.level,85); EQ(m.enable,255);
    m.r.r[0]=0x0300; m.slot(); EQ(m.enable,252); EQ(m.level,87);
    m.slot(); EQ(m.a.err,4); EQ(m.enable,0x30fc);
    Rig a;
    a.start({0x80c0,0x8040,0x8080});
    a.pin[0]=0x380;
    a.slot(); EQ(a.level,0); EQ(a.enable,1);
    a.slot(); EQ(a.level,1); EQ(a.enable,0);
    a.slot(); EQ(a.level,0); EQ(a.enable,1);
    Rig b(2);
    b.a.run=b.c[1].run=15;
    b.pin[4]=4;
    b.prog({0x80e0,0x80d1}); b.prog({0x8060},1);
    b.prog({0x82e0},2); b.prog({0x83e0},3);
    b.prog({0x84e0},0,1);
    for (auto &c:b.c) for (auto &r:c.t) r.deadline=8;
    b.until(8); EQ(b.enable,0); b.step();
    EQ(b.level,29); EQ(b.enable,31); EQ(b.a.err,0);
    for (int which:{0,1}) {
        Rig x;
        x.a.run=3;
        x.prog({0x80e0}); x.prog({0x8060, W(which?0x8040:0)},1);
        x.r.deadline=x.a.t[1].deadline=9;
        x.until(10); EQ(x.level,!which); EQ(x.enable,1);
    }
}
static void bus() {
    Rig b(2);
    EQ(b.step(rd(0,7)).data,0x5112); EQ(b.step(rd(1,7)).data,0x102);
    b.step(wr(2,0xffff,7)); b.step(wr(0x800,0xb180));
    EQ(b.step(rd(2,7)).data,0xb17f);
    b.step(wr(0,0xaffe)); EQ(b.step(rd(0)).data,0xaffe);
    b.step(wr(0x801,0xc181)); b.step(wr(0x600,1));
    b.until(10);
    EQ(b.step(rd(0x800)).grant,0); // c10 fetches t0
    EQ(b.step(rd(0x800)).data,0xb180);
    W sum=b.sum;
    EQ(b.step(wr(0x600,1)).grant,1); EQ(b.r.r[0],0xaffe); EQ(b.sum,W(sum+1));
    EQ(b.step(rd(0x609)).data,13);
    b.until(16); EQ(b.step(rd(1)).grant,0); EQ(b.step(rd(1)).data,0xaffe);
    b.step(wr(0x603,256,1)); auto drop=wr(3,1,7); drop.dropped=1;
    EQ(b.step(drop).irq,0); EQ(b.herr,1); EQ(b.step(wr(3,1,7)).irq,1);
    EQ(b.step().irq,0); EQ(b.step(rd(0x609,5)).data,0);
    b.reset(); EQ(b.time,0); EQ(b.a.data[0],0xaffe); EQ(b.a.prog[0],0xb180);
    Rig m;
    m.a.run=4;
    m.prog({0x10aa,0xc1bf,0xc1f3,0xb3f3,0x344e,0xc1c1,0xc1d1,0xb7eb,0xb9c3,0xbbd3},2);
    m.until(39);
    EQ(m.a.data[0x23f],170); EQ(m.a.data[0x303],170);
    auto &r=m.a.t[2];
    EQ(r.r[1],170); EQ(r.r[2],0x2aa);
    EQ(m.u.txc,170); EQ(m.a.lu[1].txc,170); EQ(r.r[4],0); EQ(r.r[5],0);
    Rig a;
    a.start({0xb07f,0xc081,0xc0c0,0xc1e0,0xc1c2,0xc1d1,0xb1d2,0xc180,0x80d1});
    a.r.r[1]=0xffc1; a.r.r[2]=0x7ff; a.r.r[3]=0x700;
    a.a.data[0]=42; a.a.group=0x400; a.a.memgrp=1; a.a.lu[1].rxd=13;
    a.pin[0]=1;
    a.slot(); EQ(a.r.r[0],42);
    for (int i=0;i<5;i++) {
        a.slot(); EQ(a.a.err,4); a.step(wr(0x607,4));
    }
    EQ(a.a.run,1); EQ(a.a.lu[1].txc,0);
    a.slot(); EQ(a.r.r[0],13); EQ(a.a.err,0);
    a.slot(); EQ(a.a.data[0],42); EQ(a.a.err,4);
    a.slot(); EQ(a.enable,2); EQ(a.level,0);
    auto req=rd(0x60b); req.pins=0xffff; EQ(a.step(req).data,8191);
    EQ(a.step(rd(0x601)).data,0); EQ(a.step(rd(0x700)).data,0);
}
static void events() {
    Rig m(2);
    m.a.run=8; m.c[1].run=8; m.a.irqen=0xc0;
    m.prog({0x0109,0x0309,0x0202,0xfc03,0x0111},3);
    m.prog({0,0xfc03,0xfc03,0x0301},3,1);
    m.c[1].group=0x8000;
    m.until(4); EQ(m.a.flags,0x60);
    m.until(8); EQ(m.c[1].flags,0x40); EQ(m.a.err,0x4000); EQ(m.c[1].t[3].r[7],0);
    m.until(11); EQ(m.step(wr(0x606,128)).irq,0); EQ(m.a.hev,128);
    EQ(m.c[1].t[3].r[7],1); EQ(m.step(wr(0x606,128)).irq,1); EQ(m.step().irq,0);
    m.a.group=0x8004; // t1 foreign, t3 open
    m.until(16); EQ(m.a.flags,0x60); EQ(m.a.t[3].r[7],1);
    m.step(wr(0x607,0xffff)); m.until(20);
    EQ(m.a.err,0x4000); EQ(m.a.flags,0x60);
    Rig b;
    b.start({0x0301,0xfe32,0xfa10}); b.a.group=0x400; b.a.flags=0x3200;
    b.slot(); EQ(b.a.err,4); b.step(wr(0x607,4));
    b.slot(); EQ(b.r.r[7],2); EQ(b.a.flags,0x3000); EQ(b.a.err,4);
    b.step(wr(0x607,4)); b.slot(); EQ(b.r.pc,2); EQ(b.a.err,4);
    Rig x;
    x.a.run=4; x.prog({0xfe23},2); x.a.flags=0x3200;
    x.until(3); EQ(x.a.t[2].r[7],0x23); EQ(x.a.flags,0);
}
static void txrx() {
    for (unsigned i=0;i<2;i++) for (bool msb:{false,true}) {
        Rig m;
        Probe probe;
        m.attach(0,i,Probe::tick,&probe);
        auto &u=m.a.lu[i];
        W base=0x400+256*i;
        m.step(wr(base+15,1)); m.step(); m.step(wr(base+6,2)); m.step(wr(base+1,0xa3));
        W ctrl=0x380|(msb?4:0);
        m.step(wr(base+5,ctrl)); m.step(wr(base+5,ctrl|3));
        m.step(wr(base,msb?0xb:0xd)); EQ(u.tfull,1); EQ(u.tact,0);
        m.step(wr(base,0)); EQ(u.tfull,1); EQ(u.tact,1); EQ(m.a.err2,0);
        EQ(m.a.flags,0x100<<(4*i));
        m.step(wr(base,42)); EQ(m.a.err2,4<<i);
        EQ(probe.inputs>>13,10); EQ(probe.inputs&0xf0,0xd0);
        probe.drive=64; m.step(); EQ(u.tcnt,3); EQ(u.tc,0);
        for (int b:{1,0,1,1}) {
            probe.drive=32|(b<<4); m.step();
            EQ((probe.inputs>>4)&1,b); EQ((probe.inputs>>5)&3,2);
            probe.drive=0; m.step(); EQ((probe.inputs>>5)&3,1);
        }
        EQ(u.rxd,msb?0xb:0xd); EQ(u.tsh,42); EQ(u.tact,1);
        EQ(m.a.flags,0x300<<(4*i));
        EQ(m.step(rd(base+2)).data,u.rxd);
        probe.drive=32; m.step(); W partial=u.rsh; EQ(m.step(rd(base+3)).data,partial);
        EQ(u.rsh,msb?44:12); EQ(u.rcnt,2);
        m.step(); m.step(); EQ(m.a.err2,4<<i);
        for (int b=0;b<4;b++) m.step();
        EQ(m.a.err2,5<<i);
        m.step(wr(0x608,65535)); EQ(m.a.err2,0);
    }
    Rig b;
    b.step(wr(0x400,42)); EQ(b.u.tfull,0); EQ(b.a.err2,4);
    b.step(wr(0x405,1)); EQ(b.u.tfull,0); b.step(); EQ(b.u.tact,0);
    Rig x;
    x.start({0xfe02,0xfe04}); x.u.ctrl=0x82; x.u.ron=true; x.a.flags=0x200;
    Probe p; x.attach(0,0,Probe::tick,&p);
    p.drive=0x130; x.step(); EQ(x.a.flags,0x600); EQ(x.a.err2,0);
    p.drive=0x100; x.slot(); EQ(x.a.flags,0x200);
    x.step(); EQ(x.a.flags,0x200); p.drive=0; x.step();
    p.drive=0x100; x.step(); EQ(x.a.flags,0x600);
    p.drive=32; x.step(wr(0x608,1)); EQ(x.a.err2,1);
}
static void hunt() {
    for (bool msb:{false,true}) {
        Rig m;
        m.attach(0,0,serial);
        W ctrl=0x3c8|(msb?4:0);
        m.step(wr(0x408,0x3210)); m.step(); m.step(wr(0x407,msb?0x96:0x69));
        m.step(wr(0x405,ctrl)); m.step(wr(0x405,ctrl|3)); m.step();
        for (W b:{1,0,0,1,0,1,1,0}) {
            EQ(m.u.hunt,1); m.step(pins(2|b));
        }
        EQ(m.u.hunt,0); EQ(m.u.rcnt,0); EQ(m.a.flags,0);
        m.step(pins(2)); m.step(pins(3)); EQ(m.u.rcnt,2);
        m.step(wr(0x400,1)); m.step(); EQ(m.u.tact,1);
        m.step(wr(0x400,2)); EQ(m.u.tfull,1);
        W v=m.u.rsh;
        m.step(pins(7)); EQ(m.u.rcnt,0); EQ(m.u.hunt,1); EQ(m.u.rsh,v);
        EQ(m.u.tact,0); EQ(m.u.tfull,0); EQ(m.u.rc,0);
    }
    Rig a;
    Probe p;
    a.attach(0,0,Probe::tick,&p);
    a.step(wr(0x405,0x78a));
    p.drive=32; a.step(); EQ(a.a.flags,0); EQ(a.u.hunt,1);
    a.u.ctrl=0x9a; a.u.hunt=true; a.u.seed=7; a.u.sync=0xff; a.u.rsh=65535;
    p.drive=0xc30; a.step(); EQ(a.u.crc,7); EQ(a.u.hunt,1);
    for (int i=0;i<7;i++) a.step();
    EQ(a.u.hunt,0);
}
// CRC catalogue checks on the ASCII octets 31..39. Compare the serialized
// result, including bit order, inversion and both TXC.half values.
static void crc(unsigned width,U poly,U seed,bool reflected,U check) {
    Rig m;
    m.attach(0,0,serial);
    poly<<=32-width; seed<<=32-width;
    m.step(wr(0x40b,W(poly))); m.step(); m.step(wr(0x40c,W(poly>>16)));
    m.step(); m.step(wr(0x40d,W(seed))); m.step(); m.step(wr(0x40e,W(seed>>16)));
    m.step(wr(0x409,123)); EQ(m.u.crc,seed);
    m.step(wr(0x408,0x3210)); m.step(); m.step(wr(0x406,1));
    m.step(wr(0x405,reflected?0xa1:0x85)); m.step(wr(16,8,7));
    for (unsigned byte=0x31;byte<=0x39;byte++)
        for (int b=0;b<8;b++) m.step(pins(2|((byte>>(reflected?b:7-b))&1)));
    U got=0;
    for (unsigned offset=0;offset<width;offset+=16) {
        unsigned n=std::min(width-offset,16u);
        m.step(wr(0x401,(offset?0x300:0x100)|(n-1)));
        m.step(wr(0x400,0)); m.step();
        for (unsigned i=0;i<n;i++) {
            EQ(m.u.tact,1);
            U b=m.step().level&1;
            got |= b<<(reflected?offset+i:width-offset-i-1);
        }
        EQ(m.u.tact,0);
    }
    EQ(got,check);
}
static void fabric() {
    Rig m;
    Probe a,b;
    m.attach(0,0,Probe::tick,&a); m.attach(0,1,Probe::tick,&b);
    m.step(wr(0x440,123)); m.step(wr(0x440,456)); m.step(wr(0x508,0xffed));
    m.step(wr(16,0x108,7)); EQ(a.cfg0,0);
    m.u.ctrl=128; a.drive=15; m.step(); EQ(a.cfg0,123); EQ(b.inputs&15,0);
    EQ(m.level,1); EQ(m.enable,1);
    a.drive=0; m.step(); EQ(a.cfg0,123); EQ(m.a.err2,4); EQ(b.inputs&15,3); EQ(m.enable,0);
    m.step(wr(0x406,3)); m.u.mid=1; m.u.rc=1; m.step(); EQ(a.inputs&0x300,0x100);
    m.step(); EQ(a.inputs&0x300,0x200);
    a.drive=0x300; EQ(m.step(rd(0x404)).data,0x30);
    m.reset(); EQ(a.ticks,0); EQ(m.u.cfg[0],0);
    m.start({0x7d80,0x7e80,0x7f80});
    m.u.ctrl=m.a.lu[1].ctrl=128; a.drive=8; b.drive=0;
    m.step(); EQ(m.r.r[7],0);
    b.drive=8; m.slot(); EQ(m.r.r[7],1);
    m.slot(); EQ(m.r.r[7],2);
    Rig x;
    Delay delay;
    x.attach(0,0,Delay::tick,&delay);
    x.step(wr(0x405,128)); x.step(wr(16,0x88,7));
    x.step(pins(1)); EQ(x.level,0); EQ(x.a.flags,0x400);
    x.step(); EQ(x.level,1); EQ(x.enable,1);
    Rig y;
    y.attach(0,0,Probe::tick,&a);
    y.u.poly=0x80000000; y.u.tfull=y.u.tact=true; y.u.div=1;
    y.u.ctrl=0x85; y.u.tctl=0x100;
    a.drive=0xc00; y.step(); EQ(y.u.crc,0x80000000); EQ(y.u.tsh,0x8000);
}
static void conflicts() {
    // All four threads execute LD indefinitely. RUN can always stop them.
    Rig lock;
    lock.a.prog.fill(0xb180);
    lock.a.run=15;
    lock.until(4);
    for (unsigned i=0;i<1024;i++) EQ(lock.step(rd(0)).grant,0);
    EQ(lock.step(wr(0x600,0)).grant,1); EQ(lock.a.run,0);
    // A group-1 thread cannot change a group-0 pin through a group-1 LU.
    Rig leak;
    leak.start({0xc1c0});
    leak.a.group=0x101;
    leak.pin[0]=8;
    leak.u.ctrl=0x81;
    leak.r.r[0]=1;
    leak.attach(0,0,serial);
    leak.step(); EQ(leak.level,0);
    leak.step(); EQ(leak.level,0);
    leak.step(); EQ(leak.level,0); EQ(leak.a.err,0);
    // TXD on an end with a queued successor and ALIGN.
    Rig a;
    Probe f;
    a.attach(0,0,Probe::tick,&f);
    a.u.ctrl=0xc1; a.u.div=1; a.u.tact=a.u.tfull=true;
    f.drive=128;
    a.step(wr(0x400,17)); EQ(a.u.tact,0); EQ(a.u.tfull,1);
    EQ(a.a.flags,0x100); EQ(a.a.err2,0);
    f.drive=0; a.step(); EQ(a.u.tsh,17); EQ(a.a.flags,0x100);
    // A denied pending pin cannot defeat a lower-priority permitted action.
    Rig x;
    x.a.run=3;
    x.prog({0x8060}); x.prog({0x80e0},1);
    x.r.deadline=x.a.t[1].deadline=10;
    x.until(7); EQ(x.a.err,0);
    x.step(wr(0x601,1)); x.until(10); EQ(x.a.err,0);
    x.step(); EQ(x.a.err,4); EQ(x.level,1);
    // At, sync and waitt must not cancel an action firing now.
    for (W ins:{0xa100,0xa080,0xa000}) {
        Rig m;
        m.start({0x80e0,ins}); m.r.deadline=8; m.r.r[0]=7;
        m.slot(); m.slot(); EQ(m.level,1); EQ(m.a.err,0);
        EQ(m.r.deadline,ins==0xa100?7:15);
    }
    Rig stop;
    stop.start({0x80e0}); stop.r.deadline=5;
    stop.step(); stop.step(wr(0x600,0)); EQ(stop.level,1); EQ(stop.r.pc,0);
    Rig late;
    late.start({0x80e0}); late.r.deadline=0x8005;
    late.step(); EQ(late.level,1); EQ(late.a.err,1);
    Rig wait;
    wait.start({0xf901,0xf901}); wait.r.deadline=8; wait.r.r[7]=7;
    wait.step(); EQ(wait.r.pc,0); EQ(wait.r.r[7],7);
    wait.slot(wr(0x605,1)); EQ(wait.r.pc,1); EQ(wait.r.r[7],0); EQ(wait.r.z,1);
    wait.slot(); EQ(wait.r.r[7],1); EQ(wait.r.z,0);
    Rig q;
    q.start({0x70d0,0x6080,0x7500,0x8200,0x8040});
    q.r.r[6]=0x8001;
    q.slot(pins(13)); EQ(q.r.r[7],13);
    q.slot(); EQ(q.level,1); EQ(q.r.r[6],2);
    q.slot(pins(32)); EQ(q.r.r[7],0x8006);
    q.slot(); EQ(q.enable,1); EQ(q.level,1);
    q.slot(wr(16,0x200,7)); EQ(q.level,0);
    q.step(); EQ(q.level,0);
    Rig d;
    d.u.rc=4095; d.step(); EQ(d.u.rc,0);
    d.u.rc=6; d.u.div=3; d.step(); EQ(d.u.rc,7);
    d.step(wr(0x440,1)); d.step(wr(0x441,2)); d.step(wr(0x442,3));
    EQ(d.u.cfg[0],0); d.step(); EQ(d.u.cfg[0],1); EQ(d.u.cfg[1],0);
    d.step(); EQ(d.u.cfg[1],0); EQ(d.a.err2,4); d.step(); EQ(d.u.cfg[2],3);
}
static void version_one() {
    Rig pc;
    pc.start({0xb040,0xb241,0x4001});
    pc.r.r[1]=0x610;
    pc.step(); EQ(pc.r.r[0],0);
    pc.slot(); EQ(pc.r.r[1],0x100);
    EQ(pc.slot(rd(0x610)).data,2); EQ(pc.r.pc,3);
    Rig stalled;
    stalled.start({0x9080,0xa080}); stalled.r.deadline=0x8008;
    stalled.step(); EQ(stalled.r.stale,1); EQ(stalled.r.pc,0);
    stalled.slot(pins(1)); stalled.slot(); EQ(stalled.r.stale,0);
    Rig modes;
    Probe lines;
    modes.attach(0,0,Probe::tick,&lines); lines.drive=3;
    modes.a.group=0x100; modes.pin[0]=0x108;
    modes.u.ctrl=0x80; modes.step(); EQ(modes.level,0); EQ(modes.enable,0);
    modes.pin[0]=0x109; modes.step(); EQ(modes.level,1); EQ(modes.enable,1);
    modes.u.ctrl=0; modes.step(); EQ(modes.level,0); EQ(modes.enable,0);
    // rx_cut without a current bit ends a nonempty partial word.
    modes.u.ctrl=0xf82; modes.u.ron=true;
    lines.drive=48; modes.step(); modes.step(); lines.drive=4096; modes.step();
    EQ(modes.u.rxd,3); EQ(modes.u.rlen,1); EQ(modes.u.rfull,1);
    modes.step(); EQ(modes.a.err2,0);
    Rig cmp;
    cmp.start({0x304d,0xd0ff,0x304f,0x304d});
    cmp.r.r[0]=0xffff; cmp.r.r[1]=0x1234;
    cmp.slot(); EQ(cmp.r.n,0); cmp.slot(); EQ(cmp.r.n,0);
    cmp.slot(); EQ(cmp.r.r[0],0x4123); EQ(cmp.r.n,0);
    cmp.r.r[1]=0xffff; cmp.slot(); EQ(cmp.r.n,1);
    Rig age;
    age.time=0x7ffc; age.step(); EQ(age.r.stale,1); EQ(age.a.t[1].stale,0);
    age.prog({0x80e0,0xa000,0xa080,0xa100}); age.a.run=1;
    age.until(0x8001); EQ(age.level,1); EQ(age.a.err,1);
    age.slot(); EQ(age.r.stale,1); age.slot(); EQ(age.r.stale,0);
    age.r.stale=true; age.slot(); EQ(age.r.stale,0);
    Rig host;
    host.start({0xb180,0xc180,0x0101,0x80c0});
    host.a.data[0]=0x321;
    EQ(host.step(wr(0x810,42)).grant,1); EQ(host.r.r[0],0x321);
    EQ(host.step(rd(0x610)).data,1);
    auto cancel=rd(0x800); cancel.dropped=Q_NEW_COMMAND;
    EQ(host.step(cancel).grant,0); EQ(host.herr,0);
    host.until(8); cancel=wr(0x10,12); cancel.dropped=Q_NEW_COMMAND;
    W sum=host.sum;
    EQ(host.step(cancel).grant,0); EQ(host.herr,1); EQ(host.sum,sum);
    host.a.flags=3; host.slot(wr(0x604,3)); EQ(host.a.flags,1);
    host.slot(wr(16,0x800,7)); EQ(host.level,0); EQ(host.enable,1); EQ(host.a.err,0);
    host.step(wr(17,0x580,7)); EQ(host.level,2); EQ(host.enable,1);
    Rig rx;
    Probe p;
    rx.attach(0,0,Probe::tick,&p);
    p.drive=0x130; rx.step(wr(0x405,0x382)); EQ(rx.a.flags,0);
    rx.step(); EQ(rx.a.flags,0x400); EQ(rx.u.cap,1); EQ(rx.u.rcnt,0);
    rx.step(wr(0x405,0x82)); EQ(rx.u.rcnt,1); EQ(rx.u.rnb,3);
    p.drive=0x1020; rx.step(); EQ(rx.u.rxd,1); EQ(rx.u.rlen,1);
    EQ(rx.u.rfull,1); EQ(rx.u.rcnt,0);
    p.drive=0x1000; EQ(rx.step(rd(0x404)).data,0x1008);
    EQ(p.inputs&4096,4096); EQ(rx.u.rfull,1);
    p.drive=32; EQ(rx.step(rd(0x402)).data,1); EQ(rx.u.rxd,0);
    EQ(rx.u.rfull,1); EQ(rx.a.err2,0); EQ(rx.a.flags,0x600);
    p.drive=0; rx.step(wr(0x604,0xffff)); EQ(rx.u.rfull,1);
    p.drive=48; rx.step(); EQ(rx.a.err2,1);
    p.drive=0; rx.step(rd(0x402)); EQ(rx.u.rfull,0); EQ(rx.a.flags,0);
    EQ(rx.step(rd(0x406)).data,1);
    Rig clear;
    clear.start({0xb1c2,0xb3c2}); clear.a.group=1;
    clear.u.rxd=5; clear.u.rfull=true; clear.a.flags=0x200;
    clear.step(); EQ(clear.r.r[0],5); EQ(clear.u.rfull,1); EQ(clear.a.flags,0x200);
    clear.step(wr(0x601,0)); clear.slot(); EQ(clear.u.rfull,0); EQ(clear.a.flags,0);
    Rig sync;
    sync.u.ctrl=0x1081; sync.u.div=4; sync.u.mid=1;
    sync.attach(0,0,Probe::tick,&p);
    sync.step(wr(0x401,0x400)); sync.step(wr(0x400,1));
    sync.step(); EQ(sync.u.tact,0);
    sync.step(); EQ(sync.u.tact,1);
    sync.step(); EQ(p.inputs&0xf0,0xd0);
    sync.step(); EQ(p.inputs&0x140,0x100);
    sync.step(); sync.step(); EQ(sync.a.err2,16); EQ(sync.u.tact,0);
    Rig cfg;
    cfg.step(wr(0x440,123)); cfg.step(wr(0x40f,17)); EQ(cfg.a.err2,4); EQ(cfg.u.mid,0);
    cfg.step(wr(0x405,128)); cfg.step(); EQ(cfg.u.cfg_unsafe,1); EQ(cfg.u.cfg[0],123);
    cfg.reset(); cfg.step(wr(0x466,65535)); cfg.step(); cfg.step(); cfg.step(wr(0x405,128));
    cfg.step(); EQ(cfg.u.cfg_unsafe,0); EQ(cfg.u.cfg[38],0x7fff);
}
static void api() {
    EQ(q_create(0,16,39)==nullptr,1);
    auto m=q_create(2,16,39);
    Probe p;
    EQ(q_attach(m,1,1,Probe::tick,&p),1);
    q_output o{};
    auto i=wr(0x900,0x10fe,1);
    q_step(m,&i,&o); EQ(o.grant,1);
    U v=0;
    EQ(q_read(m,"c1.prog256",&v),1); EQ(v,0x10fe);
    EQ(q_read(m,"c1.t1.pc",&v),1); EQ(v,256);
    EQ(q_read(m,"c1.lu1.rsh",&v),1); EQ(v,0);
    EQ(q_read(m,"c1.lu1.cfg39",&v),0);
    EQ(q_read(m,"c0.t0.pending.valid",&v),1); EQ(v,0);
    EQ(q_read(m,"c0.t0.r8",&v),0);
    EQ(q_read(m,"c0.t0.r0",&v),1); EQ(v,0);
    EQ(q_read(m,"c0.t0.r0.more",&v),0);
    EQ(q_read(m,"c0.data1024",&v),0);
    EQ(p.ticks,1); q_reset(m); EQ(p.ticks,0);
    q_destroy(m);
}
// A taken write to DIV starts rc and tc of its unit from 0 (section 9).
static void bit_timers() {
    // Idle unit. The count is above, below or equal to the new DIV.
    Rig i;
    i.step(wr(0x406,100)); EQ(i.u.rc,0);
    i.until(41); EQ(i.u.rc,40);
    i.step(wr(0x406,10)); EQ(i.u.rc,0); EQ(i.u.tc,0); EQ(i.u.div,10);
    i.until(51); EQ(i.u.rc,9); i.step(); EQ(i.u.rc,0); // wraps after 10 clocks
    i.step(); i.step(); EQ(i.u.rc,2);
    i.step(wr(0x406,100)); EQ(i.u.rc,0);
    i.step(); i.step(); EQ(i.u.rc,2);
    EQ(i.step(rd(0x406)).data,0); EQ(i.u.rc,3); // offset 6 reads CAP
    i.step(wr(0x40f,3)); EQ(i.u.rc,4);
    i.step(); i.step(wr(0x406,100)); EQ(i.u.rc,0); // the same value counts

    // A word of two bits. The write does not move it, its bit starts again.
    Rig a;
    a.step(wr(0x406,8)); a.step(wr(0x405,1)); a.step(wr(0x401,1)); a.step(wr(0x400,2));
    a.step(); EQ(a.u.tact,1); EQ(a.u.tc,0);
    for (int k=0;k<5;k++) a.step();
    EQ(a.u.tc,5);
    a.step(wr(0x406,4)); EQ(a.u.tc,0); EQ(a.u.rc,0); EQ(a.u.tact,1); EQ(a.u.tcnt,1);
    a.step(); a.step(); a.step(); EQ(a.u.tc,3); EQ(a.u.tcnt,1);
    a.step(); EQ(a.u.tc,0); EQ(a.u.tcnt,0); EQ(a.u.tpos,1);
    for (int k=0;k<3;k++) a.step();
    EQ(a.u.tact,1); a.step(); EQ(a.u.tact,0);

    // The bit ends by the old DIV in the clock of the write, not by the new one.
    for (bool longer:{true,false}) {
        Rig b;
        Probe p;
        b.attach(0,0,Probe::tick,&p);
        W was=longer?4:8, now=longer?8:4;
        b.step(wr(0x40f,3)); b.step(wr(0x405,1)); b.step(wr(0x406,was)); // c0, c1, c2
        b.step(wr(0x401,1)); b.step(wr(0x400,2)); b.step(); // loaded in c5
        b.step(); b.step(); b.step(); EQ(b.u.tc,3); EQ(b.u.rc,6%was);
        b.step(wr(0x406,now)); // c9: tc is 3, rc is 6 modulo the old DIV
        EQ((p.inputs>>5)&1,was==4); EQ((p.inputs>>8)&1,0); EQ((p.inputs>>6)&1,0);
        EQ(b.u.tcnt,was==4?0:1); EQ(b.u.tc,0); EQ(b.u.rc,0);
        b.step(); EQ((p.inputs>>6)&1,1); EQ((p.inputs>>9)&1,0); EQ(b.u.rc,1);
        b.step(); b.step(); EQ((p.inputs>>8)&1,0);
        b.step(); EQ((p.inputs>>8)&1,1); EQ(b.u.rc,4%now); // MID: three clocks after rc = 0
    }

    // The last bit ends in the clock of the write, with MORE and no next word.
    Rig m;
    m.step(wr(0x406,4)); m.step(wr(0x405,1)); m.step();
    m.step(wr(0x401,0x400)); m.step(wr(0x400,1));
    m.step(); m.step(); m.step(); m.step(); EQ(m.u.tc,3); EQ(m.u.tact,1);
    m.step(wr(0x406,9)); EQ(m.u.tact,0); EQ(m.a.err2,16); EQ(m.u.tc,0); EQ(m.u.rc,0);

    // The next word is loaded in the clock of the write. Its bit has the new DIV.
    Rig l;
    l.step(wr(0x406,4)); l.step(wr(0x405,1)); l.step(); l.step(wr(0x401,0)); l.step(wr(0x400,1));
    l.step(); l.step(wr(0x400,0)); EQ(l.u.tfull,1); // loaded in c5
    l.step(); l.step(); EQ(l.u.tc,3); l.a.flags=0;
    l.step(wr(0x406,6)); // c9: rc is 0, not at its end
    EQ(l.u.tact,1); EQ(l.u.tfull,0); EQ(l.u.tsh,0); EQ(l.u.tc,0); EQ(l.u.rc,0); EQ(l.a.flags,0x100);
    for (int k=0;k<5;k++) l.step();
    EQ(l.u.tact,1); EQ(l.u.tc,5); l.step(); EQ(l.u.tact,0); EQ(l.a.err2,0);

    // restart in the clock of the write. With ALIGN the word is dropped as well.
    for (bool align:{false,true}) {
        Rig x;
        Probe p;
        x.attach(0,0,Probe::tick,&p);
        x.step(wr(0x406,20)); x.step(wr(0x405,align?0xc1:0x81)); x.step(wr(0x401,3));
        x.step(wr(0x400,5)); x.step(); x.step(); x.step(); EQ(x.u.tc,2);
        p.drive=128; x.step(wr(0x406,7));
        EQ(x.u.rc,0); EQ(x.u.tc,0); EQ(x.u.tact,!align); EQ(x.u.div,7);
        p.drive=0; x.step(); EQ(x.u.rc,1); EQ(x.u.tc,!align);
    }

    // TXSYNC: a buffered word waits for the end of the receive timer.
    Rig s;
    s.step(wr(0x406,8)); s.step(wr(0x405,0x1001)); s.step(wr(0x400,1));
    s.until(7); EQ(s.u.rc,6); EQ(s.u.tact,0);
    s.step(wr(0x406,5)); EQ(s.u.rc,0); EQ(s.u.tact,0); // c7, new DIV from c8
    s.until(12); EQ(s.u.rc,4); EQ(s.u.tact,0);
    s.step(); EQ(s.u.tact,1); EQ(s.u.rc,0); EQ(s.u.tc,0);

    // TXSYNC while sending: the bit ends 'DIV' clocks after the write.
    Rig y;
    y.step(wr(0x406,8)); y.step(wr(0x405,0x1001)); y.step(wr(0x401,1)); y.step(wr(0x400,2));
    y.until(9); EQ(y.u.tact,1); EQ(y.u.rc,0); // loaded in c8, rc was 7
    y.until(14); EQ(y.u.rc,5);
    y.step(wr(0x406,3)); EQ(y.u.rc,0); EQ(y.u.tc,0); EQ(y.u.tcnt,1);
    y.step(); y.step(); EQ(y.u.tcnt,1); y.step(); EQ(y.u.tcnt,0); EQ(y.u.rc,0);

    // TXSYNC after a restart, when rc and tc differ: both go to 0.
    Rig z;
    Probe q;
    z.attach(0,0,Probe::tick,&q);
    z.step(wr(0x406,8)); z.step(wr(0x405,0x1081)); z.step(wr(0x401,1)); z.step(wr(0x400,2));
    z.until(11); EQ(z.u.tc,2); q.drive=128; z.step(); q.drive=0; EQ(z.u.rc,0); EQ(z.u.tc,3);
    z.step(); EQ(z.u.rc,1); EQ(z.u.tc,4);
    z.step(wr(0x406,8)); EQ(z.u.rc,0); EQ(z.u.tc,0);

    // A write one clock after another one is lost and leaves the timers alone.
    Rig c;
    c.step(wr(0x406,50)); c.until(10); EQ(c.u.rc,9);
    c.step(wr(0x40f,1)); c.step(wr(0x406,3)); // MID taken, DIV lost
    EQ(c.u.div,50); EQ(c.u.rc,11); EQ(c.a.err2,4);
    c.step(wr(0x406,40)); EQ(c.u.rc,0); EQ(c.u.div,40); // the third is taken
    c.step(wr(0x406,30)); EQ(c.u.rc,1); EQ(c.u.div,40);
    c.step(wr(0x406,30)); EQ(c.u.rc,0); EQ(c.u.div,30);

    // The same with a word on its way, and a thread that writes first.
    Rig h;
    h.a.lu[0].ctrl=h.a.lu[1].ctrl=1;
    h.start({0xc1c6}); h.r.r[0]=60;
    h.u.tact=true; h.u.tc=17; h.u.div=100;
    EQ(h.step(wr(0x406,9)).grant,0); // c4: the thread has the bus
    EQ(h.u.div,60); EQ(h.u.rc,0); EQ(h.u.tc,0); EQ(h.a.lu[1].rc,5);
    EQ(h.step(wr(0x406,9)).grant,1); // c5: one clock after, lost
    EQ(h.u.div,60); EQ(h.u.rc,1); EQ(h.u.tc,1); EQ(h.a.err2,4);

    // Each unit has its own timers and its own two clocks between writes.
    Rig u;
    u.start({0xc1c6}); u.r.r[0]=60;
    EQ(u.step(wr(0x506,9)).grant,0); EQ(u.u.rc,0); EQ(u.a.lu[1].rc,5);
    EQ(u.step(wr(0x506,9)).grant,1); EQ(u.u.rc,1); EQ(u.a.lu[1].rc,0);
    EQ(u.a.lu[1].div,9); EQ(u.a.err2,0);

    // Host and thread in the same clock, each on the unit of its own cluster.
    Rig two(2);
    two.start({0xc1c6}); two.r.r[0]=60;
    EQ(two.step(wr(0x406,9,1)).grant,1);
    EQ(two.u.rc,0); EQ(two.c[1].lu[0].rc,0);
    EQ(two.a.lu[1].rc,5); EQ(two.c[1].lu[1].rc,5);

    // A thread of another group: denied, not taken.
    Rig d;
    d.a.group=0x100;
    d.start({0xc1c6,0x41ff}); d.r.r[0]=60;
    d.step(); EQ(d.a.err,4); EQ(d.u.div,0); EQ(d.u.rc,5);
    d.step(wr(0x406,60)); EQ(d.u.rc,0); // the host may
}
static void prepare(Model &m,U seed) {
    for (unsigned j=0;j<m.clusters;j++) {
        auto &c=m.c[j];
        q_generate(seed,j,c.prog.data(),c.data.data());
        c.run=15;
        c.group=0xf000;
        for (unsigned i=0;i<2;i++) {
            m.attach(j,i,serial);
            c.lu[i].ctrl=0xf83; c.lu[i].psel=0x3210; c.lu[i].div=5;
        }
    }
    for (unsigned i=0;i<14;i++) m.pin[i]=(i%m.clusters)<<2;
}
static void power_up() {
    // The same seed gives the same words, in every memory of both clusters, and registers are untouched.
    q_model *a=q_create(2,16,39), *b=q_create(2,16,39);
    q_scramble(a,7); q_scramble(b,7);
    U x=0,y=0,different=0;
    for (const char *path : {"c0.data0","c0.data1023","c1.data5","c0.prog9","c1.prog1023"}) {
        EQ(q_read(a,path,&x),1); EQ(q_read(b,path,&y),1); EQ(x,y); different|=x;
    }
    EQ(different!=0,true);
    EQ(q_read(a,"c0.t0.r0",&x),1); EQ(x,0u);
    q_destroy(a); q_destroy(b);
}

static void random_tests() {
    for (U seed=0;seed<32;seed++) {
        Model m(2);
        prepare(m,seed);
        Memory p{},d{};
        q_generate(seed,0,p.data(),d.data());
        EQ(p==m.c[0].prog,1); EQ(d==m.c[0].data,1); EQ(p==m.c[1].prog,0);
        unsigned laps[2][4]{};
        for (unsigned i=0;i<4096;i++) {
            unsigned t=i&3;
            m.step(pins(i*7919));
            for (unsigned j=0;j<2;j++) {
                auto &c=m.c[j];
                if (i>=4 && c.t[t].pc==256*t) ++laps[j][t];
                EQ(c.t[t].pc>>8,t); EQ(c.err&0x8888,0);
            }
        }
        for (auto &row:laps) for (auto n:row) EQ(n>=2,1);
    }
}
static void bench(unsigned n,U clocks) {
    Model m(n); prepare(m,123);
    U x=1;
    auto start=std::chrono::steady_clock::now();
    for (U i=0;i<clocks;i++) {
        x=x*1664525u+1013904223u;
        m.step(pins(W(x>>16)));
    }
    double seconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-start).count();
    std::printf("%u cluster(s), %u clocks, %.4f s, %.0f clocks/s, final pins %04x\n",
                n,clocks,seconds,clocks/seconds,m.level);
}
int main(int argc,char **argv) {
    alu(); jumps(); execution(); timed(); matrix(); bus(); events(); txrx(); hunt();
    crc(32,0x04c11db7,0xffffffff,true,0xcbf43926);
    crc(16,0x8005,0xffff,true,0xb4c8);
    crc(5,5,31,true,0x19);
    crc(15,0x4599,0,false,0x059e);
    fabric(); conflicts(); version_one(); bit_timers(); api(); power_up(); random_tests();
    std::printf("PASS %u checks\n",checks);
    if (argc>1) for (unsigned n:{1,2}) bench(n,std::strtoul(argv[1],nullptr,10));
}
