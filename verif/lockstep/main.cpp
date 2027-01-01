#include "Vcore.h"
#include "Vcore___024root.h"
#include "rtl.h"
#include "model.hpp"
#include <chrono>
#include <fstream>
#include <iostream>
#include <sstream>
#include <vector>
#include <array>
#include <string>
#include <cstdlib>
#include "fabric.h"
using quartet::W;
using quartet::U;
using quartet::B;
#include "host.h"
#include "stimulus.h"
#include "coverage.h"
#if VM_COVERAGE
#include "verilated_cov.h"
#endif

struct Entry {U time; W pc,ins;};
struct Trace {
    Entry ins[11]{};
    unsigned n{};
    void push(Entry e){ins[n++%11]=e;}
    void print() const {
        for(unsigned j=n>11?n-11:0;j<n;j++) {
            auto a=ins[j%11];
            std::string text,line;
            std::ifstream dict("build/asm.txt");
            for(int i=0;i<=a.ins && getline(dict,line);i++) text=line;
            fprintf(stderr,"  %u  pc=%03x  %04x  %s\n",a.time,a.pc,a.ins,text.c_str());
        }
    }
};
struct Failure {std::string signal;unsigned clock,cluster,thread;};
uint64_t clocks;
Counts bins;
bool quiet;
struct Test {
#if VM_COVERAGE
    static Vcore &shared(){static Vcore dut;return dut;}
    Vcore &d=shared(); // Verilator registers one set of coverage counters per instance.
#else
    Vcore d;
#endif
    Vcore___024root &r=*d.rootp;
    quartet::Model m{NC,16,39};
    Logic fab[NC][2]{};
    Trace trace[NC][4]{};
    Port port{};
    unsigned seed, cycle{}, cluster{}, thread{};
    Random random;
    W sample{}, delayed{};
    unsigned burst{};
    Test(unsigned seed,int fault):seed(seed),random{seed+193} {
#ifdef MUT
        d.fault_i=fault;
#endif
        d.host_cs_n_i=1;d.host_mosi_i=d.host_sck_i=d.pin_i=0;
#if VM_COVERAGE
        for(int c=0;c<NC;c++)for(int i=0;i<1024;i++){RTL_data[i]=0;RTL_prog[i]=0;}
#endif
        d.rst_n=0;
        for(int k=0;k<4;k++){d.clk=0;d.eval();d.clk=1;d.eval();}
        d.rst_n=1;
#ifdef MUT
        // Exercise reset omissions with live counters, including TIME[31:16].
        auto warm=[&]() {
#include "../mutants/reset.h"
        };
        if(seed==0 && warm()){
            for(int i=0;i<65545;i++){d.clk=0;d.eval();d.clk=1;d.eval();}
            d.rst_n=0;
            for(int i=0;i<4;i++){d.clk=0;d.eval();d.clk=1;d.eval();}
            d.rst_n=1;
        }
#endif
        for(int c=0;c<NC;c++)for(int u=0;u<2;u++)m.attach(c,u,Logic::tick,&fab[c][u]);
    }
    [[noreturn]] void fail(const char *name,uint64_t a,uint64_t b,int index=-1) {
        std::string signal=name;
        if(index!=-1) signal+="["+std::to_string(index)+"]";
        if(signal=="err")thread=__builtin_ctz(unsigned(a^b))/4;
        if(!quiet) {
            fprintf(stderr,"FAIL N=%d seed=%u clock=%u cluster=%u thread=%u %s RTL=0x%llx expected=0x%llx\n",
                    NC,seed,cycle,cluster,thread,signal.c_str(),(unsigned long long)a,(unsigned long long)b);
            if(trace[cluster][thread].n)trace[cluster][thread].print();
            else fprintf(stderr,"  No instruction yet for this thread.\n");
        }
        throw Failure{signal,cycle,cluster,thread};
    }
    void check(const char *name,uint64_t a,uint64_t b,int i=-1) {
        if(a!=b) fail(name,a,b,i);
    }
    void state(int c) {
        cluster=c;
        auto &a=m.c[c];
        thread=(cycle-1)&3;
#define FIELD(x) check(#x,RTL_##x,a.x)
        FIELD(run);FIELD(group);FIELD(memgrp);FIELD(irqen);
        FIELD(flags);FIELD(hev);FIELD(err);FIELD(err2);
#undef FIELD
        const W lag[]={RTL_lag0_q,RTL_lag1_q,RTL_lag2_q,RTL_lag3_q};
        auto regs=std::array{&RTL_place0_q,&RTL_written,&RTL_place2_q,&RTL_place3_q};
        for(int j=0;j<4;j++){
            thread=(m.time-j)&3;
            auto &v=a.t[thread];
            check("pc",RTL_pc>>(10*thread)&1023,v.pc);
            check("z",RTL_z>>j&1,v.z);check("n",RTL_n>>j&1,v.n);
            check("stale",RTL_stale>>j&1,v.stale);
            check("deadline",W(m.time+(j<2?-j:4-j)-lag[j]),v.deadline);
            check("pending",RTL_pending>>thread&RTL_run>>thread&1,v.pending.valid);
            if(v.pending.valid) {
                check("pending.pin",RTL_pin>>(4*thread)&15,v.pending.pin);
                check("pending.level",RTL_level>>thread&1,v.pending.level);
                check("pending.enable",RTL_enable>>thread&1,v.pending.enable);
            }
            if(memcmp(regs[j]->data(),v.r,16))
                for(int k=0;k<8;k++) check("r",W((*regs[j])[k/2]>>(16*(k%2))),v.r[k],k);
        }
        thread=cycle&3;
        for(int u=0;u<2;u++) {
            auto &b=a.lu[u];
#define LU(x) check(#x,RTL_##x,b.x,u)
            // Timer state. Event timing comes from the model through fabric.inputs.
            LU(div);LU(mid);LU(tc);LU(rc);
            LU(ctrl);LU(txc);LU(sync);LU(psel);LU(poly);LU(seed);LU(crc);LU(cap);
            LU(tbuf);LU(tctl);LU(tfull);LU(tact);LU(tcnt);LU(tag);LU(tmore);LU(cfg_busy);
            LU(rsh);LU(ron);LU(hunt);LU(rxd);LU(rlen);LU(rnb);LU(rfull);LU(rcnt);LU(ev);LU(line_late);
#undef LU
            W word=RTL_tsh;
            if(RTL_flip) {
                word=0;
                for(int k=0;k<16;k++) word|=(RTL_tsh>>k&1)<<(15-k);
            }
            check("tsh",word,b.tsh,u);
            check("tpos",RTL_tpos^(RTL_flip?15:0),b.tpos,u);
            const auto &slot=b.pipe[2];
            check("cfg.strobe",RTL_fab_cfg_we,slot.valid?1ULL<<slot.index:0,u);
            if(slot.valid){
                static constexpr W masks[]={65535,0x777f,0x7777,0x3f7,0x7fff};
                check("cfg.word",RTL_cfg_data&(slot.index<34?65535:masks[slot.index-34]),slot.data,u);
            }
            check("elements",RTL_ff,fab[c][u].ff,u);
            check("pin_q",RTL_prev,fab[c][u].prev,u);
#ifndef ALT
            check("counter",RTL_counter,fab[c][u].counter,u);
#endif
        }
    }
    void memory(int c,bool prog,int i) {
        cluster=c;
        if(prog) check("program",RTL_prog[i],m.c[c].prog[i],i);
        else check("data",RTL_data[i],m.c[c].data[i],i);
    }
    void tick(int cs,int sck,int bit) {
        ++clocks;
        cycle=m.time;
        thread=cycle&3;
        cluster=0;
        if(!burst) {sample=random()&8191; burst=random()%16;}
        else --burst;
        W observed=delayed;
        delayed=(sample&~3)|((cycle/5&1)<<1)|((d.pin_enable_o&1)?d.pin_level_o&1:sample&1);
        if(seed==1000012)delayed=(delayed&~3)|((~d.pin_enable_o)&2);
#ifdef FIXTURE
        d.pin_i=delayed;
#else
        d.pin_i=observed;
#endif
        d.host_cs_n_i=cs;d.host_sck_i=sck;d.host_mosi_i=bit;
        d.clk=0;d.eval();
        check("TIME",RTL_now,cycle);
        check("high_late",RTL_high_late,m.high[thread]);
        check("level",d.pin_level_o,m.pads());check("enable",d.pin_enable_o,m.enable);
        check("irq",d.host_irq_o,m.irq);
        check("SUM",RTL_sum,port.sum);check("HERR",RTL_herr,port.herr);
        check("model.SUM",RTL_sum,m.sum);check("model.HERR",RTL_herr,m.herr);
        if(port.herr)++bins.herr;
        if(RTL_pin_we||cycle==0||check_pins){
            for(int p=0;p<14;p++) {
                int cfg=(RTL_cfg_group>>(2*p)&3)|((RTL_cfg_cluster>>p&1)<<2)|((RTL_cfg_source>>p&1)<<3)|
                  ((RTL_cfg_line>>(3*p)&7)<<4)|((RTL_cfg_mode>>(2*p)&3)<<7)|((RTL_cfg_invert>>p&1)<<9);
                check("pin.cfg",cfg,m.pin[p],p);
            }
            check_pins=RTL_pin_we;
        }
        auto req=port.step(d,r,m,[&](auto n,auto a,auto b){check(n,a,b);});
        req.pins=observed;
        int data[NC],prog[NC];
        for(int c=0;c<NC;c++) {
            state(c);
            const auto &a=m.c[c];
            bool exec=(a.run>>thread&1)&&a.fetched[0].valid;
            check("execute",RTL_exec,exec);
            if(exec) {
                trace[c][thread].push({cycle,a.t[thread].pc,a.fetched[0].word});
                check("instruction",RTL_ins,a.fetched[0].word);
            }
            bins.sample(r,c,m,req);
            // Check both kinds of missing writes, even if a later store overwrites the word.
            bool host=req.valid&&req.write&&req.cluster==c&&(RTL_host_gnt>>c&1);
            data[c]=host&&req.address<1024?req.address:-1;
            prog[c]=host&&(req.address>>10)==2?req.address&1023:-1;
            if(exec&&RTL_ins>>12==12){
                int s=(RTL_ins>>6)&7, offset=RTL_ins&63;
                int addr=s<6?(a.t[thread].r[s]+offset)&4095:
                         s==6?256*thread+offset:offset>=48?256*(thread^1)+(offset&15):1024;
                if(addr<1024&&((a.memgrp>>(2*(addr>>7)) ^ a.group>>(2*thread))&3)==0)data[c]=addr;
            }
            check("data.we",RTL_data_we,data[c]>=0);
            check("program.we",RTL_prog_we,prog[c]>=0);
            if(data[c]>=0)check("data.address",RTL_data_addr,data[c]);
            if(prog[c]>=0)check("program.address",RTL_prog_addr,prog[c]);
        }
        auto out=m.step(req);
        check("model.grant",bool(RTL_host_gnt)||(req.valid&&req.cluster>=NC),out.grant);
        if(port.response.valid)port.answer=out.data;
        for(int c=0;c<NC;c++)for(int u=0;u<2;u++) {
            cluster=c;
            if(m.c[c].lu[u].cfg_unsafe)throw Unsafe{};
            check("fabric.inputs",RTL_fab_in,fab[c][u].input,u);
            check("fabric.outputs",RTL_fab_out,fab[c][u].output,u);
        }
        d.clk=1;d.eval();
        for(int c=0;c<NC;c++){
            if(data[c]>=0)memory(c,false,data[c]);
            if(prog[c]>=0)memory(c,true,prog[c]);
        }
    }
    bool check_pins{};
    struct Unsafe {};
    void run(const Script &s) {
        auto idle=[&](int n,int cs){while(n--)tick(cs,0,0);};
        auto word=[&](W w,int bits=16){
            for(int i=15;i>=16-bits;i--)for(int k=0;k<6;k++)tick(0,k<3,(w>>i)&1);
        };
        for(auto &tr:s) {
            idle(3+tr.delay,1);idle(3,0);
            word(tr.addr);
            for(unsigned k=0;k<tr.data.size();k++){
                if(k)idle(tr.extra,0);
                word(tr.data[k],k+1==tr.data.size()?16-tr.cut:16);
            }
            bins.abort+=!!tr.cut;
        }
        idle(32,1);
        bins.grant_at_deadline+=port.grant_at_deadline;
        bins.late_grant+=port.late_grant;
        bins.late_after_drop+=port.late_after_drop;
        bins.cancel+=port.cancelled;bins.drop+=port.dropped;bins.timeout+=port.missed;
        for(int c=0;c<NC;c++)for(int i=0;i<1024;i++){memory(c,false,i);memory(c,true,i);}
    }
};
#ifdef MUT
#include "campaign.h"
#endif
#include "reduce.h"
int main(int argc,char **argv){
    unsigned first=argc>1?std::stoul(argv[1]):3, count=argc>2?std::stoul(argv[2]):1;
    int fault=argc>3?std::stoi(argv[3]):0;
    std::ifstream file("build/functions.txt");
    std::string name;
    while(file>>name) {
        Words bits(39);
        for(auto &w:bits)if(!(file>>std::hex>>w))throw std::runtime_error("Bad function words");
        compiled.push_back(bits);
    }
#ifdef MUT
    if(auto p=getenv("CAMPAIGN"))return campaign(std::stoul(p));
#endif
    if(getenv("REPLAY"))count=1;
    auto seconds=getenv("SECONDS_LIMIT");
    double limit=seconds?std::stod(seconds):0;
    unsigned ran=0;
    int failed=0,unsafe=0;
    bool suite=getenv("SUITE")!=nullptr&&!getenv("REPLAY");
    unsigned directed[]={0,1,2,1000001,1000002,1000003,1000004,1000005,1000006,1000007,1000008,1000009,1000014,1000015,1000016,
#ifdef ALT
        1000010,1000011,1000012,1000013,
#endif
    };
    auto start=std::chrono::steady_clock::now();
    unsigned extra=suite?std::size(directed):0;
    unsigned first_used=first;
    for(unsigned i=0;i<count+extra;i++){
        if(limit>0 && i>=extra+compiled.size() && std::chrono::duration<double>(std::chrono::steady_clock::now()-start).count()>=limit)break;
        ++ran;
        unsigned seed=i<extra?directed[i]:first+i-extra;
        auto replay_path=getenv("REPLAY");
        auto s=replay_path?replay(replay_path,seed,fault):generate(seed);
        if(replay_path)first_used=seed;
        try {Test(seed,fault).run(s);}
        catch(Test::Unsafe&){++unsafe;}
        catch(Failure &f){
            ++failed;
            if(auto mode=getenv("REDUCE")){
                reduce(s,seed,fault,f,std::string(mode)=="exact");
                break;
            }
            if(failed==3)break;
        }
    }
    double elapsed=std::chrono::duration<double>(std::chrono::steady_clock::now()-start).count();
    printf("N=%d first=%u random=%u directed=%u failures=%d undefined_CFG=%d clocks=%llu clocks/s=%.0f\n",
        NC,first_used,ran-std::min(ran,extra),std::min(ran,extra),failed,unsafe,(unsigned long long)clocks,clocks/elapsed);
    if(auto p=getenv("BINS")){std::ofstream o(p);bins.dump(o);}
#if VM_COVERAGE
    Verilated::threadContextp()->coveragep()->write("build/coverage.dat");
#endif
    return failed?1:0;
}
