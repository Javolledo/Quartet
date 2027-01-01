#include "model.hpp"
#include <stdexcept>
#include <string_view>
#include <charconv>
#include <new>
#include <random>

namespace quartet {
namespace {
bool bit(U x, unsigned n) { return (x>>n)&1; }
unsigned group(W field, unsigned i) { return (field>>(2*i))&3; }
void put(W &word, unsigned i, bool value) {
    word = (word & ~(1u<<i)) | (unsigned(value)<<i);
}
struct Write { bool valid{}; B addr{}; W value{}; };
// Only these effects must be merged after BOTH clusters have executed.
struct Effects {
    W raise{}, clear{}, notify{}, error{}, error2{};
    Write lu[2]{}, sys{};
    B read{};
    W mask{}, level{}, enable{};
};
struct Cycle {
    Model &m;
    q_input in;
    q_output out{};
    unsigned t;
    W fab[2][2]{};
    Effects fx[2]{};
    explicit Cycle(Model &model, q_input input): m(model), in(input), t(m.time&3) {}
    void drive(unsigned j, unsigned owner, unsigned pin, bool level, bool enable);
    void execute(unsigned j, W ins);
    W access(unsigned j, bool host, bool write, W addr, W data);
    void pins();
    void commit(unsigned j);
    q_output run();
};

bool tx_end(const Unit &u) {
    return u.tact && (bit(u.ctrl,12)?u.rc:u.tc)==((u.div-1)&4095);
}
W evaluate(Fabric f, const Unit &u, unsigned other, W pins) {
    if (!f.tick) return 0;
    W src=pins|(other<<13), x=0;
    for (unsigned i=0;i<4;i++) x |= bit(src,(u.psel>>(4*i))&15)<<i;
    put(x,4,bit(u.tsh,u.tpos));
    put(x,5,tx_end(u));
    put(x,6,(bit(u.ctrl,12)?u.rc:u.tc)<u.mid);
    put(x,7,u.tact);
    put(x,8,u.rc==u.mid);
    put(x,9,u.rc==((u.div-1)&4095));
    put(x,10,bit(u.crc,31));
    put(x,11,u.hunt);
    put(x,12,!u.hunt && u.rcnt==(u.rcnt?u.rnb:((u.ctrl>>8)&15)));
    bool en=bit(u.ctrl,7);
    W y=f.tick(f.ctx,x|(U(u.tag)<<13),en,u.cfg,0);
    return en?y&8191:0;
}

W crc_half(const Unit &u) {
    W v = bit(u.tctl,9) ? W(u.crc) : W(u.crc>>16);
    if (!bit(u.ctrl,2)) {
        W reversed=0;
        for (int i=0;i<16;i++) reversed |= bit(v,i)<<(15-i);
        v=reversed;
    }
    return bit(u.ctrl,5) ? W(~v) : v;
}
void update_unit(Unit &u, W y, Write w, unsigned i, Effects &fx, W time, unsigned cfg_words) {
    const bool msb=bit(u.ctrl,2), restart=bit(y,7), flush=restart && bit(u.ctrl,6);
    const bool end=tx_end(u), rx_end=u.rc==((u.div-1)&4095);
    const bool tx=bit(u.ctrl,0), full=u.tfull;
    const bool load=tx && full && !flush &&
        (u.tact ? end && !bit(y,6) && !u.tcnt : !bit(u.ctrl,12) || rx_end);
    B ev=(y>>8)&3, raise=(ev&~u.ev)<<2;
    if (raise&4) u.cap=time;
    u.ev=ev;
    u.line_late=(y>>2)&3;

    // The CRC load mux is the one consumer of the new CRC in this clock.
    if ((w.valid && w.addr==9) || (bit(u.ctrl,4) && u.hunt && !u.tact)) u.crc=u.seed;
    else if (bit(y,11)) u.crc=(u.crc<<1) ^ ((bit(u.crc,31)!=bit(y,10))?u.poly:0);
    if (!u.tact && !load) u.tag=(u.txc>>4)&15;
    if (!tx || flush) {
        u.tact=u.tfull=false;
        u.tc=0;
        if (full) raise|=1;
    } else if (load) {
        u.tsh=bit(u.tctl,8)?crc_half(u):u.tbuf;
        u.tcnt=u.tctl&15;
        u.tpos=!msb?0:bit(u.tctl,8)?15:u.tcnt;
        u.tmore=bit(u.tctl,10);
        u.tag=(u.tctl>>4)&15;
        u.tc=0;
        u.tact=true;
        u.tfull=false;
        raise|=1;
    } else if (u.tact) {
        u.tc=end?0:(u.tc+1)&4095;
        if (end && !bit(y,6)) {
            if (!u.tcnt) {
                u.tact=false;
                if (u.tmore) fx.error2|=16<<i;
            } else {
                --u.tcnt;
                u.tpos=(u.tpos+(msb?15:1))&15;
            }
        }
    }
    u.rc=(restart || rx_end)?0:(u.rc+1)&4095;
    bool valid=bit(y,5), read=bit(fx.read,i);
    bool done=false;
    if (!u.ron || flush) {
        u.hunt=bit(u.ctrl,3);
        u.rcnt=0;
    } else if (u.hunt) {
        if (valid) {
            u.rsh=(u.rsh<<1)|bit(y,4);
            if (u.rcnt<7) ++u.rcnt;
            else {
                W pattern=u.sync;
                if (!msb) {
                    pattern=0;
                    for (int b=0;b<8;b++) pattern|=bit(u.sync,b)<<(7-b);
                }
                if ((u.rsh&255)==pattern) { u.hunt=false; u.rcnt=0; }
            }
        }
    } else {
        if (!u.rcnt) u.rnb=(u.ctrl>>8)&15;
        if (valid) {
            if (msb) u.rsh=(u.rsh<<1)|bit(y,4);
            else put(u.rsh,u.rcnt,bit(y,4));
        }
        unsigned n=u.rcnt+valid;
        done=(valid && u.rcnt==u.rnb) || (bit(y,12) && n);
        if (done) {
            u.rxd=u.rsh&((1u<<n)-1);
            u.rlen=n-1;
            raise|=2;
            if (u.rfull && !read) fx.error2|=1<<i;
        }
        u.rcnt=done?0:n;
    }
    u.ron=bit(u.ctrl,1);
    u.rfull=done || (u.rfull && !read);
    fx.raise|=raise<<(8+4*i);
    auto &slot=u.pipe[0];
    if (slot.valid) u.cfg[slot.index]=slot.data;
    u.pipe[0]=u.pipe[1];
    u.pipe[1]=u.pipe[2];
    u.pipe[2]={};
    bool blocked=u.cfg_busy;
    u.cfg_busy=false;
    if (!w.valid || w.addr>=64+cfg_words) return;
    if ((w.addr>=6 && w.addr<=8) || w.addr>=11) {
        if (blocked) { fx.error2|=4<<i; return; }
        u.cfg_busy=true;
    }
    W v=w.value;
    switch(w.addr) {
    case 0:
        if (!tx || (full && !load && !flush)) fx.error2 |= 4<<i;
        if (tx) { u.tbuf=v; u.tctl=u.txc; u.tfull=true; }
        break;
    case 1: u.txc=v&2047; break;
    case 5: u.ctrl=v&8191; break;
    // A taken write starts both timers. This clock ran with the old DIV.
    case 6: u.div=v&4095; u.tc=u.rc=0; break;
    case 7: u.sync=v&255; break;
    case 8: u.psel=v; break;
    case 11: u.poly=(u.poly&0xffff0000u)|v; break;
    case 12: u.poly=(u.poly&65535)|(U(v)<<16); break;
    case 13: u.seed=(u.seed&0xffff0000u)|v; break;
    case 14: u.seed=(u.seed&65535)|(U(v)<<16); break;
    case 15: u.mid=v&4095; break;
    default:
        if (w.addr>=64) {
            static constexpr W masks[]={0xffff,0x777f,0x7777,0x03f7,0x7fff};
            if (w.addr>=98 && w.addr<=102) v&=masks[w.addr-98];
            u.pipe[2]={true,B(w.addr-64),v};
        }
    }
}

void Cycle::drive(unsigned j, unsigned owner, unsigned p, bool v, bool e) {
    auto &f=fx[j];
    if (p>=14 || (m.pin[p]&7)!=(j*4+group(m.c[j].group,owner))) {
        f.error |= 4<<(4*owner);
        return;
    }
    f.mask|=1<<p;
    put(f.level,p,v);
    put(f.enable,p,e);
}
W Cycle::access(unsigned j, bool host, bool write, W addr, W data) {
    auto &c=m.c[j];
    auto &f=fx[j];
    unsigned g=group(c.group,t);
    B a=addr&255;
    auto denied=[&]() -> W {
        if (write && !host) f.error |= 4<<(4*t);
        return 0;
    };
    if (addr<1024) {
        if (!write) return c.data[addr];
        if (!host && g!=group(c.memgrp,addr>>7)) return denied();
        c.data[addr]=data;
    } else if (addr<0x600) {
        unsigned i=(addr>>8)&1;
        auto &u=c.lu[i];
        if (write) {
            if (!host && g!=group(c.group,4+i)) return denied();
            if (!(a<=1 || (a>=5 && a<=9) || (a>=11 && a<=15) || a>=64)) return denied();
            f.lu[i]={true,a,data};
        } else switch(a) {
        case 2:
            if (host || g==group(c.group,4+i)) {
                f.read|=1<<i;
                f.clear|=0x200<<(4*i);
            }
            return u.rxd;
        case 3: return u.rsh;
        case 4: return u.tact|(u.tfull<<1)|(u.hunt<<2)|(((fab[j][i]>>8)&3)<<4)|(u.rcnt<<8)|(u.rfull<<3)|(u.rlen<<12);
        case 6: return u.cap;
        case 9: return W(u.crc);
        case 10: return W(u.crc>>16);
        }
    } else if (addr<0x700) {
        if (!write) switch(a) {
        case 0: return c.run;
        case 4: return c.flags;
        case 6: return c.hev;
        case 7: return c.err;
        case 8: return c.err2;
        case 9: return W(m.time);
        case 10: return W(m.time>>16);
        case 11: return in.pins;
        case 16: case 17: case 18: case 19: return c.t[a-16].pc;
        } else if (host) f.sys={true,a,data};
        else if (a==12 || a==13) {
            for (unsigned p=0;p<8;p++) if (bit(data,8+p))
                drive(j,t,p,a==13 || bit(data,p),a==12);
        } else return denied();
    } else if (host && (addr>>10)==2) {
        if (!write) return c.prog[addr&1023];
        c.prog[addr&1023]=data;
    } else return denied();
    return 0;
}

void Cycle::execute(unsigned j, W ins) {
    auto &c=m.c[j];
    auto &r=c.t[t];
    auto &f=fx[j];
    const unsigned op=ins>>12, d=(ins>>9)&7, s=(ins>>6)&7, imm=ins&255;
    const unsigned p=(ins>>8)&15, k=ins&15;
    W &dst=r.r[d];
    const W src=r.r[s], pc=r.pc, diff=W(m.time-r.deadline);
    const bool due=r.stale || diff<0x8000;
    const W target=(pc+int(ins&255)-(ins&256))&1023;
    const W inputs=in.pins | ((c.lu[t/2].line_late>>1)<<13) |
                             ((c.lu[1-t/2].line_late>>1)<<14);
    auto error=[&](unsigned mask){ f.error|=mask<<(4*t); };
    auto flags=[&](W v){ r.z=!v; r.n=bit(v,15); };
    auto drop=[&](){
        if (r.pending.valid) error(2);
        r.pending.valid=false;
    };
    auto timed=[&](bool v,bool e){
        drop();
        if (!due) r.pending={true,B(p),v,e};
        else {
            if (diff || r.stale) error(1);
            drive(j,t,p,v,e);
        }
    };
    auto wait=[&](bool met,bool poll,bool timeout) {
        if (!met && !poll && !(timeout && due)) { r.pc=pc; return false; }
        r.z=!met; r.n=false;
        return true;
    };
    r.pc=(pc+1)&1023;
    switch(op) {
    case 0:
        if (!p) break;
        if (p==2) { f.notify|=(imm&3)<<(2*t); break; }
        if (p>3) { error(8); break; }
        for (unsigned l=0;l<4;l++) {
            unsigned mask=group(imm,l), to=t^l, dest=p==1?j:1-j;
            if (!mask) continue;
            if (dest<m.clusters && (bit(m.c[dest].group,12+to) ||
                (p==1 && group(c.group,to)==group(c.group,t))))
                fx[dest].raise|=mask<<(2*to);
            else error(4);
        }
        break;
    case 1: dst=bit(ins,8)?(imm<<8)|(dst&255):imm; break;
    case 2:
        if (bit(ins,8)) dst&=imm;
        else dst+=int(imm)-(imm>=128?256:0);
        flags(dst); break;
    case 3:
        switch(k) {
        case 0: dst+=src; break;
        case 1: dst-=src; break;
        case 2: dst&=src; break;
        case 3: dst|=src; break;
        case 4: dst^=src; break;
        case 5: dst=~src; break;
        case 6: dst=src<<1; break;
        case 7: dst=src>>1; break;
        case 8: dst=src; return;
        case 9: dst=(src<<8)|(src>>8); return;
        case 10:
            dst=0;
            for (int i=0;i<16;i++) dst^=bit(src,i);
            break;
        case 11: dst=W(m.time); return;
        case 12: dst=m.high[t]; return;
        case 13: r.z=dst==src; r.n=dst<src; return;
        case 14: dst=(t<<8)|(src&255); return;
        case 15: dst=(src>>4)|(src<<12); return;
        }
        flags(dst); break;
    case 4: {
        const bool take[]={true,r.z,!r.z,r.n,!r.n,due,!due,false};
        if (d==7) r.pc=src&1023;
        else if (take[d]) r.pc=target;
        break;
    }
    case 5: if (--dst) r.pc=target; break;
    case 6: case 7: {
        bool msb=bit(ins,7), schedule=op==6 && bit(ins,6);
        unsigned n=bit(ins,4) && !schedule ? 4:1;
        unsigned base=p&~(n-1), mask=(1u<<n)-1;
        if (op==6) {
            W &osr=r.r[6];
            unsigned v=msb?osr>>(16-n):osr&mask;
            osr=msb?W(osr<<n):W(osr>>n);
            if (schedule) { timed(v,true); break; }
            for (unsigned b=0;b<n;b++) drive(j,t,base+b,bit(v,b),true);
        } else {
            W &isr=r.r[7];
            unsigned v=(inputs>>base)&mask;
            isr=msb?W((isr<<n)|v):W((isr>>n)|(v<<(16-n)));
        }
        if (bit(ins,5)) drive(j,t,k,op==7,true);
        break;
    }
    case 8: {
        bool v=bit(ins,7), e=bit(ins,6);
        if (bit(ins,5)) timed(v,e);
        else {
            drive(j,t,p,v,e);
            if (bit(ins,4)) drive(j,t,k,!v,e);
        }
        break;
    }
    case 9: wait(bit(inputs,p)==bit(ins,7),bit(ins,5),bit(ins,6)); break;
    case 10:
        switch((ins>>7)&3) {
        case 0: if (due) r.deadline+=dst; else r.pc=pc; break;
        case 1: drop(); r.stale=false; r.deadline=W(m.time+dst); break;
        case 2: drop(); r.stale=false; r.deadline=dst; break;
        case 3: error(8); break;
        }
        break;
    case 11: case 12: {
        unsigned offset=ins&63;
        unsigned page[]={4+t/2,5-t/2,6,t^1};
        W addr=s<6?(src+offset)&4095:s==6?(t<<8)+offset:
               (page[offset>>4]<<8)|(offset&15);
        // A self-read of PC observes the address of this instruction.
        if (op==11 && addr==0x610+t) dst=pc;
        else {
            W result=access(j,false,op==12,addr,dst);
            if (op==11) dst=result;
        }
        break;
    }
    case 13:
        if (bit(ins,8)) flags(dst&imm);
        else { r.z=dst==imm; r.n=dst<imm; }
        break;
    case 14: dst=r.pc; r.pc=target; break;
    case 15: {
        W seen=0, clear=0;
        if (bit(ins,9)) {
            for (unsigned n=0;n<2;n++) {
                unsigned i=t/2^n, shift=8+4*i, mask=(imm>>(4*n))&15;
                if (!mask) continue;
                if (group(c.group,t)!=group(c.group,4+i)) { error(4); continue; }
                unsigned found=(c.flags>>shift)&mask;
                seen|=found<<(4*n);
                clear|=found<<shift;
            }
        } else {
            seen=(c.flags>>(2*t))&imm&3;
            clear=seen<<(2*t);
        }
        if (wait(seen,bit(ins,10),bit(ins,8))) {
            f.clear|=clear;
            if (bit(ins,11)) r.r[7]=seen;
        }
        break;
    }
    }
}

void Cycle::pins() {
    for (unsigned p=0;p<14;p++) {
        W cfg=m.pin[p];
        unsigned j=(cfg>>2)&1, line=(cfg>>4)&7;
        W lines=group(m.c[j].group,4+line/4)==(cfg&3)?fab[j][line/4]:0;
        bool v=bit(m.level,p), e=bit(m.enable,p);
        auto &f=fx[j];
        if (bit(cfg,3)) v=bit(lines,line%4)^bit(cfg,9);
        else if (bit(f.mask,p)) v=bit(f.level,p)^bit(cfg,9);
        switch((cfg>>7)&3) {
        case 0: if (bit(f.mask,p)) e=bit(f.enable,p); break;
        case 1: e=true; break;
        case 2: e=bit(lines,(line%4)^1); break;
        case 3: e=!v; break;
        }
        put(m.level,p,v);
        put(m.enable,p,e);
    }
}
void Cycle::commit(unsigned j) {
    auto &c=m.c[j];
    auto &f=fx[j];
    for (unsigned i=0;i<2;i++) {
        update_unit(c.lu[i],fab[j][i],f.lu[i],i,f,W(m.time),m.cfg_words);
    }
    if (f.sys.valid) {
        W v=f.sys.value;
        switch(f.sys.addr) {
        case 0: c.run=v&15; break;
        case 1: c.group=v; break;
        case 2: c.memgrp=v; break;
        case 3: c.irqen=v&511; break;
        case 4: f.clear|=v; break;
        case 5: f.raise|=v&255; break;
        case 6: c.hev&=~v; break;
        case 7: c.err&=~v; break;
        case 8: c.err2&=~v; break;
        }
    }
    c.flags=(c.flags&~f.clear)|f.raise;
    c.hev|=f.notify;
    c.err|=f.error;
    c.err2|=f.error2;
    for (unsigned n=0;n<4;n++) if (!bit(c.run,n)) {
        c.t[n].pc=n<<8;
        c.t[n].pending.valid=false;
    }
}
q_output Cycle::run() {
    in.pins&=8191;
    in.address&=4095;
    in.cluster&=7;
    bool irq=false;
    for (unsigned j=0;j<m.clusters;j++) {
        auto &c=m.c[j];
        irq |= (c.irqen & c.hev)!=0 || (bit(c.irqen,8) && (c.err || c.err2 || m.herr));
        for (unsigned i=0;i<2;i++) {
            auto &u=c.lu[i];
            if (bit(u.ctrl,7) && (u.pipe[0].valid || u.pipe[1].valid || u.pipe[2].valid))
                u.cfg_unsafe=true;
            fab[j][i]=evaluate(m.fabric[j][i],u,c.lu[1-i].line_late,in.pins);
        }

        // Visit lowest priority first. Check each permission even on collisions.
        for (int n=3;n>=0;n--) {
            auto &r=c.t[n];
            auto &a=r.pending;
            if (bit(c.run,n) && a.valid && r.deadline==W(m.time)) {
                drive(j,n,a.pin,a.level,a.enable);
                a.valid=false;
            }
        }
        unsigned next=t^2;
        bool fetching=bit(c.run,next);
        Fetch exec=c.fetched[0];
        c.fetched[0]=c.fetched[1];
        c.fetched[0].valid &= bit(c.run,(t+1)&3);
        c.fetched[1]={fetching,fetching?c.prog[c.t[next].pc]:W(0)};
        bool active=exec.valid && bit(c.run,t);
        bool busy=active && ((exec.word>>12)==11 || (exec.word>>12)==12);
        W age=W(m.time-c.t[t].deadline);
        if (age>=0x7ffc && age<0x8000) c.t[t].stale=true;
        // Observe PC and all other state before execution. Writes take effect at commit.
        bool available=(in.address>>10)==2 ? !fetching :
                       !busy || (in.write && (in.address>>8)==6);
        if (in.valid && in.cluster==j && available) {
            out.grant=1;
            out.data=access(j,true,in.write,in.address,in.data);
        }
        if (active) execute(j,exec.word);
    }
    pins();
    for (unsigned j=0;j<m.clusters;j++) commit(j);
    if (in.valid && in.cluster>=m.clusters) {
        out.grant=1;
        if (in.cluster==7) {
            unsigned a=in.address;
            if (!in.write) switch(a) {
            case 0: out.data=0x5112; break;
            case 1: out.data=(m.luts<<4)|m.clusters; break;
            case 2: out.data=m.sum; break;
            case 3: out.data=m.herr; break;
            } else if (a==2) m.sum=in.data;
            else if (a==3) m.herr&=~in.data;
            else if (a>=16 && a<30) {
                m.pin[a-16]=in.data&1023;
                put(m.level,a-16,bit(in.data,10));
                put(m.enable,a-16,((in.data>>7)&3)==3 ? !bit(in.data,10) : bit(in.data,11));
            }
        }
    }
    if (out.grant && in.write && !(in.cluster==7 && in.address==2)) m.sum+=in.data;
    if ((in.dropped&Q_HOST_ERROR) || ((in.dropped&Q_NEW_COMMAND) && in.valid && in.write && !out.grant)) m.herr=1;
    m.high[t]=W(m.time>>16);
    ++m.time;
    m.irq=irq;
    out.irq=irq;
    out.level=m.pads();
    out.enable=m.enable;
    return out;
}
} // namespace

// An open-drain uio pin drives 0 or nothing, whatever its level is.
W Model::pads() const {
    W out=level;
    for (unsigned p=0;p<8;p++) if (((pin[p]>>7)&3)==3) put(out,p,false);
    return out;
}

Model::Model(unsigned n, unsigned l, unsigned w): clusters(n), luts(l), cfg_words(w) {
    if (n<1 || n>2 || l>255 || w>192) throw std::invalid_argument("quartet size");
    reset();
}
void Model::attach(unsigned j, unsigned i, q_fabric fn, void *ctx) {
    if (j>=clusters || i>=2) throw std::out_of_range("fabric");
    fabric[j][i]={fn,ctx};
    if (fn) fn(ctx,0,0,c[j].lu[i].cfg,1);
}
void Model::reset() {
    time=level=enable=sum=herr=0;
    irq=false;
    for (auto &v:high) v=0;
    for (auto &v:pin) v=0;
    for (unsigned j=0;j<clusters;j++) {
        auto &a=c[j];
        a.run=a.group=a.memgrp=a.irqen=a.flags=a.hev=a.err=a.err2=0;
        for (auto &v:a.fetched) v={};
        for (unsigned t=0;t<4;t++) { a.t[t]={}; a.t[t].pc=t<<8; }
        for (unsigned i=0;i<2;i++) {
            a.lu[i]={};
            auto f=fabric[j][i];
            if (f.tick) f.tick(f.ctx,0,0,a.lu[i].cfg,1);
        }
    }
}
q_output Model::step(q_input in) { return Cycle(*this,in).run(); }
} // namespace quartet

struct q_model : quartet::Model {
    using Model::Model;
    q_context_ops ops[2][2]{};
    uint64_t generation{};
};

// The copied Model still points to the live borrowed contexts. Their private
// copies belong to the snapshot and are never ticked.
struct q_snapshot {
    const q_model *owner;
    q_model image;
    void *saved[2][2]{};
    explicit q_snapshot(const q_model *m): owner(m), image(*m) {}
    ~q_snapshot() {
        for (unsigned j=0;j<image.clusters;++j)
            for (unsigned i=0;i<2;++i)
                if (saved[j][i]) image.ops[j][i].drop(saved[j][i]);
    }
    bool matches(const q_model *m) const {
        return owner==m && image.generation==m->generation;
    }
};

// Model has const size fields. Reconstruct in place, keeping the C handle.
static void replace_model(q_model &dst, const q_model &src) {
    dst.~q_model();
    new (&dst) q_model(src);
}

namespace {
using Path=std::string_view;
bool index_of(Path &p, Path prefix, unsigned limit, unsigned &index) {
    if (p.substr(0,prefix.size())!=prefix) return false;
    auto first=p.data()+prefix.size(), last=p.data()+p.size();
    auto result=std::from_chars(first,last,index);
    if (result.ec!=std::errc{} || index>=limit) return false;
    if (result.ptr!=last && (*result.ptr!='.' || result.ptr+1==last)) return false;
    p.remove_prefix(result.ptr-first+prefix.size()+(result.ptr!=last));
    return true;
}
bool lookup(const q_model &m, Path p, uint32_t &v) {
    unsigned i,j,k;
#define FIELD(o,x) if (p==#x) { v=(o).x; return true; }
#define ARRAY(o,x,n) if (index_of(p,#x,n,k)) { if (!p.empty()) return false; v=(o).x[k]; return true; }
    FIELD(m,time) FIELD(m,level) FIELD(m,enable) FIELD(m,irq) FIELD(m,sum) FIELD(m,herr)
    FIELD(m,clusters) FIELD(m,luts) FIELD(m,cfg_words)
    ARRAY(m,pin,14) ARRAY(m,high,4)
    if (!index_of(p,"c",m.clusters,i)) return false;
    auto &c=m.c[i];
    FIELD(c,run) FIELD(c,group) FIELD(c,memgrp) FIELD(c,irqen)
    FIELD(c,flags) FIELD(c,hev) FIELD(c,err) FIELD(c,err2)
    ARRAY(c,prog,1024) ARRAY(c,data,1024)
    if (index_of(p,"t",4,j)) {
        auto &r=c.t[j];
        FIELD(r,pc) FIELD(r,z) FIELD(r,n) FIELD(r,deadline) FIELD(r,stale)
        FIELD(r,pending.valid) FIELD(r,pending.pin) FIELD(r,pending.level) FIELD(r,pending.enable)
        ARRAY(r,r,8)
    } else if (index_of(p,"lu",2,j)) {
        auto &u=c.lu[j];
        FIELD(u,txc) FIELD(u,ctrl) FIELD(u,div) FIELD(u,sync) FIELD(u,psel) FIELD(u,mid) FIELD(u,cap)
        FIELD(u,tpos) FIELD(u,tmore) FIELD(u,rfull) FIELD(u,rlen) FIELD(u,rnb) FIELD(u,ron)
        FIELD(u,cfg_busy) FIELD(u,cfg_unsafe)
        FIELD(u,poly) FIELD(u,seed) FIELD(u,crc) FIELD(u,tsh) FIELD(u,tbuf)
        FIELD(u,tctl) FIELD(u,tc) FIELD(u,rsh) FIELD(u,rxd) FIELD(u,rc)
        FIELD(u,tfull) FIELD(u,tact) FIELD(u,hunt) FIELD(u,tcnt) FIELD(u,tag)
        FIELD(u,rcnt) FIELD(u,ev) FIELD(u,line_late)
        ARRAY(u,cfg,m.cfg_words)
        if (index_of(p,"pipe",3,k)) {
            FIELD(u.pipe[k],valid) FIELD(u.pipe[k],index) FIELD(u.pipe[k],data)
        }
    } else if (index_of(p,"fetched",2,j)) {
        FIELD(c.fetched[j],valid) FIELD(c.fetched[j],word)
    }
#undef ARRAY
#undef FIELD
    return false;
}
}
extern "C" {
q_model *q_create(unsigned n,unsigned l,unsigned w) {
    try { return new q_model(n,l,w); } catch (...) { return nullptr; }
}
void q_destroy(q_model *m) { delete m; }
void q_reset(q_model *m) { if (m) m->reset(); }
void q_scramble(q_model *m,uint32_t seed) {
    if (!m) return;
    std::mt19937 rng(seed);
    for (unsigned j=0;j<m->clusters;j++) {
        for (uint16_t &word : m->c[j].prog) word=uint16_t(rng());
        for (uint16_t &word : m->c[j].data) word=uint16_t(rng());
    }
}
int q_attach(q_model *m,unsigned j,unsigned i,q_fabric fn,void *ctx) {
    if (!m || j>=m->clusters || i>=2) return 0;
    ++m->generation;
    m->ops[j][i]={};
    m->attach(j,i,fn,ctx);
    return 1;
}
int q_attach_stateful(q_model *m,unsigned j,unsigned i,q_fabric fn,void *ctx,q_context_ops ops) {
    if (!fn || !ctx || !ops.clone || !ops.copy || !ops.drop || !q_attach(m,j,i,fn,ctx)) return 0;
    m->ops[j][i]=ops;
    return 1;
}
q_snapshot *q_save(const q_model *m) {
    if (!m) return nullptr;
    auto *s=new (std::nothrow) q_snapshot(m);
    if (!s) return nullptr;
    for (unsigned j=0;j<m->clusters;++j) for (unsigned i=0;i<2;++i) {
        auto f=m->fabric[j][i];
        if (!f.tick || !f.ctx) continue;
        auto clone=m->ops[j][i].clone;
        if (!clone || !(s->saved[j][i]=clone(f.ctx))) { delete s; return nullptr; }
    }
    return s;
}
int q_resave(const q_model *m,q_snapshot *s) {
    if (!m || !s || !s->matches(m)) return 0;
    replace_model(s->image,*m);
    for (unsigned j=0;j<m->clusters;++j) for (unsigned i=0;i<2;++i)
        if (s->saved[j][i]) m->ops[j][i].copy(s->saved[j][i],m->fabric[j][i].ctx);
    return 1;
}
int q_restore(q_model *m,const q_snapshot *s) {
    if (!m || !s || !s->matches(m)) return 0;
    replace_model(*m,s->image);
    for (unsigned j=0;j<m->clusters;++j) for (unsigned i=0;i<2;++i)
        if (s->saved[j][i]) m->ops[j][i].copy(m->fabric[j][i].ctx,s->saved[j][i]);
    return 1;
}
void q_snapshot_destroy(q_snapshot *s) { delete s; }
void q_step(q_model *m,const q_input *in,q_output *out) {
    if (m && in && out) *out=m->step(*in);
}
int q_read(const q_model *m,const char *path,uint32_t *v) {
    return m && path && v && lookup(*m,path,*v);
}
}
