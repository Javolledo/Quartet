using Words=std::vector<W>;
struct Transfer {
    unsigned addr;
    Words data;
    int delay=0, extra=0, cut=0;
    bool program() const {return addr>=0x8000 && addr<0xa000 && (addr&0xc00)==0x800;}
};
using Script=std::vector<Transfer>;
std::vector<Words> compiled;
struct Random {
    U x;
    U operator()(){x^=x<<13; x^=x>>17; x^=x<<5; return x;}
};
Script generate(unsigned seed) {
    Script s;
    Random rnd{seed+2357};
    auto wr=[&](unsigned a,Words v){s.push_back({a|0x8000,v});};
    auto rd=[&](unsigned a,int size){s.push_back({a,Words(size+1)});};
    if(seed==1000014){
        // Write DIV while idle, then change it during a long word. The
        // reference model alone decides when each timer should restart.
        wr(0x405,{3,511});wr(0x401,{15});wr(0x400,{0xa55a});
        wr(0x406,{3});rd(0x404,4);s.back().delay=4200;return s;
    }
    if(seed==1000008){
        // Sweep every timed pin from every thread, including denied pins.
        Words code={0x12ff,0x13ff,0xc3ec,0xc3ed,0x1200,0xc3ec,0x1010};
        for(int p=0;p<16;p++){
            code.insert(code.end(),{0xa080,W(0x80e0|(p<<8)),0xa000,
                                    0xa080,W(0x8020|(p<<8)),0xa000});
        }
        code.push_back(0x4000);
        for(int t=0;t<4;t++)wr(0x800+256*t,code);
        wr(0x600,{15});rd(0x609,2);s.back().delay=132000;return s;
    }
    if(seed==1000015 || seed==1000016){
        // The four threads act on the pins in the same clock, 120 times, each with its own level and enable.
        // Two pins whose numbers are the complement of each other are as likely as the same pin.
        const int c=seed==1000016 ? NC-1 : 0;
        wr(0x7010,Words(14,W(4*c)));
        Words code[4];
        for(int t=0;t<4;t++){
            code[t]={W(0x1028-t),0x1220};
            if(t) code[t].push_back(0xf001);        // thread 0 starts them all
            else code[t].insert(code[t].end(),{0,0,0,0,0,0,0x0154});
            code[t].push_back(0xa080);
        }
        for(int i=0;i<120;i++){
            const int p=rnd()%14;
            for(int t=0;t<4;t++){
                const U x=rnd()>>8;
                const int pin=x%4==0 ? int(x>>2)%16 : x%4==1 ? 15-p : p;
                code[t].insert(code[t].end(),{W(0x8020|(pin<<8)|(x>>8&0xc0)),0xa200});
            }
        }
        for(int t=0;t<4;t++){code[t].push_back(0x4000);wr(c*4096+0x800+256*t,code[t]);}
        wr(c*4096+0x600,{15});rd(0x600,2);s.back().delay=4500;return s;
    }
    if(seed==1000005 || seed==1000006){
        // Grant on the next read's first bit or on the last bit of a new command.
        for(int i=0;i<4;i++) wr(0x800+i*256,Words(seed==1000005?50:74,0xb180));
        wr(0x600,{15});rd(0,seed==1000005?3:0);rd(0x7000,2);return s;
    }
    if(seed==1000007){
        // Stall a shared timer. Write TXD on a flush. Exercise every ALU and jump function.
        wr(0x440,{0xffff});wr(0x460,{1,0,0,0x0100});
        wr(0x405,{0x1081,4});wr(0x400,{0x83});s.back().delay=4096;
        wr(0x405,{0});wr(0x463,{0x1000});wr(0x405,{0xc1});wr(0x400,{3});
        Words code={0x1014,0xa080,0x8fe0,0xa100,0x1014,0xa080,0x8ee0,0xc080,0xc1c6,0xc1c6};
        for(int i=0;i<16;i++)code.push_back(0x3000+i);
        for(int i=0;i<7;i++)code.push_back(0x4001+512*i);
        code.insert(code.end(),{0x4e00,0x4000});
        wr(0x800,code);wr(0x600,{1});rd(0x600,9);
        return s;
    }
    if(seed==1000004){
        // A block permission check, a timed action on pin 3 and a cross-cluster line.
        wr(0x602,{0xc000});wr(0x701c,{3});
        wr(0x800,{0x100c,0xa080,0x83e0,0xc180,0x60b1,0x8100,0x41fa});
        wr(0x600,{1});rd(0,2);s.back().extra=1;
        if(NC==2){
            wr(0x1540+34,{0x8888});wr(0x1505,{128});
            wr(0x7010,{0x4c,0x5c});rd(0x1600,2);
        }
        return s;
    }
    if(seed==1000009){
        // RUN ends at R. All four threads load in every slot from R+4
        // through R+199. Bit 15 arrives at R+200, the first free slot.
        // The reply at R+201 missed the deadline by one clock.
        for(int i=0;i<4;i++) wr(0x800+i*256,Words(49,0xb180));
        wr(0,{0x7135,0x2424,0xf00d});wr(0x600,{15});rd(0,4);
        s.back().delay=2;return s;
    }
    if(seed==1000002){
        // Deadline R+198. Drop the next read at R+204. The old read
        // gets the bus at R+224. Its reply must leave this slot empty.
        for(int i=0;i<4;i++) wr(0x800+i*256,Words(55,0xb180));
        wr(0,{0x7135,0x2424,0xf00d});wr(0x600,{15});rd(0,4);return s;
    }
    if(seed==1000003){
        // CRC in both orders. Exercise both halves with inversion, then change order mid-word.
        for(int order=0;order<2;order++) {
            wr(0x405,{W(33+4*order),16});wr(0x40d,{0xabcd,0x1278});wr(0x409,{0});
            for(int half=0;half<2;half++) {
                wr(0x401,{W(0x10f+512*half)});wr(0x400,{1});
                wr(0x405,{W(33+4*(1-order))});wr(0x405,{W(33+4*order)});
            }
        }
        return s;
    }
#ifdef ALT
    if(seed>=1000010&&seed<=1000013){
        int which=seed-1000010;
        std::ifstream in("build/examples.txt");
        for(int i=0;i<=which;i++){
            int length,n;
            if(!(in>>length)) throw std::runtime_error("Run inputs.py");
            Words code(length);
            for(auto &x:code)in>>x;
            if(i==which) wr(0x800,code);
            in>>n;
            while(n--){
                unsigned a; W v;
                in>>a>>v;
                if(i==which)wr(a,{v});
            }
        }
        if(!which)wr(1,{0x59});
        if(which==2)wr(0x7010,{0x400,0x400});
        if(which==3){
            wr(0x440,{1});wr(0x405,{0x785,4,0,0xfff8});wr(0x40f,{2});
            wr(0x7010,{0x400,0x98,0x88});
        }
        wr(0x600,{1});wr(0x605,{1});rd(0x606,3);
        s.back().delay=20000;
        return s;
    }
#endif
    if(seed==1000001){wr(0x800,{0x16fc,0x1705,0xb8d4});wr(0x600,{1});return s;}
    if(seed==0) {wr(0x800,{0x20ff});wr(0x600,{1});return s;}
    if(seed==1 || seed==2) {
        for(int i=0;i<4;i++) wr(0x800+i*256,Words(73,0xb180));
        wr(0x600,{15}); wr(0,{0x1234,0x5678}); s.back().extra=seed==1?3:2;
        return s;
    }
    wr(0x7002,{0x1234,1});rd(0x7000,5);
    wr(0x6fff,{0xabcd,0xffff});rd(0x6fff,2);
    Words pins(14);
    for(int p=0;p<14;p++) pins[p]=p<4?0:rnd();
    wr(0x7010,pins);
    for(int c=0;c<NC;c++) {
        unsigned base=c*4096;
        wr(base+0x601,{0xf000,0,511,65535,255,255,65535,63});
        wr(base,{W(rnd()),W(rnd()),0x8000,65535});
        for(int u=0;u<2;u++) {
            int a=base+0x400+256*u;
            Words bits(39);
            for(auto &x:bits)x=rnd();
#ifdef ALT
            bits[0]=(seed+c+u)%8;
#else
            if(!u && !compiled.empty()) bits=compiled[(seed-3+c)%compiled.size()];
            // Sweep all legal selector codes over 16 seeds. Leave LUTs random.
            if(u && seed<19){
                auto sel=[&](int i){return (seed+7*i+3*c)&15;};
                for(int j=0;j<16;j++)for(int i=0;i<4;i++){
                    W &v=bits[2*j+1];
                    v=(v&~(15<<(4*i)))|(sel(4*j+i)<<(4*i));
                }
                for(int j=0;j<13;j++){
                    int shift=(j%4)*4;
                    W &v=bits[34+j/4];
                    v=(v&~(15<<shift))|(sel(j)<<shift);
                }
                for(int j=0;j<3;j++)
                    bits[38]=(bits[38]&~(15<<(5*j)))|(sel(j)<<(5*j));
            }
#endif
            wr(a+64,bits);
            W ctrl=0x83|((seed%16)<<8)|((seed&1)*4);
            if(u)ctrl|=0x18;
#ifdef ALT
            if(bits[0]==2) ctrl|=4096;
            if(bits[0]==3) ctrl|=64;
#endif
            wr(a,{1,W(0x400|(rnd()&1023)),0,0,0,ctrl,W(1+rnd()%12),0,0x3210,0,0,
                 0x1db7,0x04c1,65535,65535,2});
            wr(a+9,{1});wr(a,{W(rnd())});
            rd(a,16);
        }
        for(int t=0;t<4;t++) {
            Words code;
            if(seed%4==0) {
                code.resize(48);
                for(auto &x:code)x=rnd();
            } else if(seed%4==1) {
                unsigned op=(seed/4+t+c*4)%16;
                code={0x1004,0x1280,0x13ff,0x1cff,0x1d80};
                for(int i=0;i<16;i++) {
                    W x=op*4096+(rnd()&4095);
                    if(op==3)x=(x&0xfff0)|i;
                    if(op==6||op==7||op==8)x=(x&0xff0f)|(i<<4);
                    if(op==15)x=0xf000|(i<<8)|255;
                    if(op==9)x=(x&0xff1f)|((i%8)<<5);
                    if(op==4||op==5||op==14)x=(x&0xfe00)|1;
                    code.push_back(x);
                }
            } else {
                code={W(0x1014-t),0xa080,0x80e0,0x8040,0x8040,0x8040,
                      0xa080,0x8060,0x80e0,0xa080,0x1004,0xa080,0x8060,
                      0x1201,0x1380,0x1cff,0x1d88,0xc3c6,0xc3cf,0xc3c1,
                      0xcdc0,0xcdc0,0xb5c2,0x01ff,0x03ff,0x0203,0xfeff,
                      0xfc03,0xcdec,0xcded,0x0400,0xa180,0x1000,0xa080,0x8060};
                for(int i=0;i<28;i++) {
                    W x=rnd();
                    switch(x>>12){
                    case 4: case 5: case 14:x=(x&0xfc00)|1;break;
                    case 9:x|=32;break;
                    case 10:x=0xa080;break;
                    case 15:x|=1024;break;
                    case 12:x=(x&0xfe3f)|0x1c0;break;
                    }
                    code.push_back(x);
                }
            }
            code.push_back(0x4000|((-int(code.size()))&511));
            wr(base+0x800+t*256,code);
        }
        wr(base+0x600,{15});
        rd(base+0x800,3); // no program slots
        wr(base+0x800,{0x1111,0x2222});
        wr(base+0x604,{65535,255,255,65535,63});
        rd(base+0x600,20);
        wr(base+0x600,{W(1+(rnd()%14)),W(rnd()),W(rnd()),W(rnd())});
        wr(base+0x810,{0x1c55,0x60b1}); rd(base+0x810,2);
    }
    for(int i=0;i<48;i++) {
        int base=(rnd()%NC)*4096;
        unsigned a[]={0,0x3fe,0x400,0x500,0x501,0x405,0x508,0x40b,0x50f,0x4fe,0x600,0x601,0x604,0x607,0x610,0x800,0xfff};
        int address=base+a[rnd()%std::size(a)];
        if(i%7==0) address=0x7010+rnd()%14;
        if(i%9==0) address=0x7002;
        if(rnd()%3==0)rd(address,1+rnd()%5);
        else wr(address,{W(rnd()),W(rnd()),W(rnd())});
        s.back().delay=rnd()%37;
        s.back().extra=(rnd.x>>12)%9;
        if(i%11==0)s.back().cut=1+rnd()%15;
        if(i%16==5) {
            // A word each way, then a new DIV, shorter or longer than the time gone by.
            const int unit=base+0x400+256*(rnd()%2);
            wr(unit+5,{W(0x83|(rnd()&0x1f04)),W(16+rnd()%240)});
            wr(unit+1,{15});wr(unit,{W(rnd())});
            const unsigned span=rnd()%2?16:256;
            wr(unit+6,{W(1+rnd()%span)});
            s.back().delay=rnd()%512;
        }
    }
    for(int c=0;c<NC;c++) {
        wr(c*4096+0x600,{0});wr(c*4096+0x800,{0x80e0,0x41ff});
        wr(c*4096+0x600,{1});
    }
    rd(0x7000,4);

    s.back().delay=8192;
    return s;
}
