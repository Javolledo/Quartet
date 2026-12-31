#pragma once
#include <algorithm>
#include <cstdint>
#include <cstring>

// Section 10. Resolve the static part of routing once per configuration.
struct Logic {
    using W = uint16_t;
    using U = uint32_t;
    U input{};
    // Only count configurations actually evaluated with FABEN set.
    static inline uint64_t routes[80][16]{}, clear_hit{}, step_hit{}, wrap_hit{}, sat_hit{}, idle_hit{};
    W ff{}, output{}, prev{}, counter{}, config[39]{};
    bool ready{};
    unsigned char src[16][4]{}, taps[13]{}, ctl[3]{};
    void route(const W *cfg) {
        ready = true;
        memcpy(config,cfg,sizeof config);
        const int group[][4]={{0,1,17,18},{4,5,6,7},{8,9,13,14},{2,3,15,16}};
        const int pool[]={35,36,37,38,39,10,11,12,19,20,21,22,23,24,25,26,
                          27,28,29,30,31,32,33,34};
        for(int e=0;e<16;e++) for(int i=0;i<4;i++) {
            int v=(cfg[2*e+1]>>(4*i))&15, d=e/4;
            routes[4*e+i][v]++;
            if(v<8) {
                int h=v/2, a=(i+12-h*d)%4, b=(a+3)%4;
                src[e][i]=group[h][v%2 ? std::max(a,b) : std::min(a,b)];
            } else {
                int want=(v<14 ? i : (i+2)%4), pos=v<14 ? v-8 : (2*d+v-14)%6;
                for(int t=0;t<24;t++) if((t+e)%4==want && pos--==0) src[e][i]=pool[t];
            }
        }
        for(int j=0;j<13;j++) {
            int v=(cfg[34+j/4]>>(4*(j%4)))&(j==4?15:7);
            routes[64+j][v]++;
            taps[j]=v==8 ? 17 : v==9 ? 18 : 40; // bit 40 is always zero
            int rank=0;
            for(int e=0;e<16;e++) for(int a:{0,1,3,5,9,10,12})
                if((j+a)%16==e && ++rank==v) taps[j]=19+e;
        }
        for(int k=0;k<3;k++) {
            int v=(cfg[38]>>(5*k))&15;
            routes[77+k][v]++;
            const int pace[]={40,5,7,8,9}, clear[]={40,0,4,7,17};
            ctl[k]=v>=5 ? 19+v-5 : (k==1?clear:pace)[v];
        }
    }

    W real(U x, const W *cfg) {
        if(!ready || memcmp(config,cfg,sizeof config)) route(cfg);
        bool tc=counter==((cfg[37]>>4)&15);
        uint64_t bus=x | (prev<<17) | (uint64_t(ff)<<19) |
                     (uint64_t(counter)<<35) | (uint64_t(tc)<<39);
        auto bit=[&](int i){return unsigned(bus>>i)&1;};
        W table=0;
        for(int e=0;e<16;e++) {
            if(e==8) bus^=uint64_t((table^ff)&cfg[32]&255)<<19;
            auto p=src[e];
            int a=bit(p[0])+2*bit(p[1])+4*bit(p[2])+8*bit(p[3]);
            table|=((cfg[2*e]>>a)&1)<<e;
        }
        auto control=[&](int k){return bit(ctl[k])^((cfg[38]>>(5*k+4))&1);};
        bool count=control(0), clear=control(1), ce=control(2);
        bus^=uint64_t((table^ff)&cfg[32]&0xff00)<<19;
        W out=0;
        for(int j=0;j<13;j++) out|=(bit(taps[j]) ^ unsigned(j<4 && (cfg[34]&(8<<(4*j)))))<<j;
        ff^=(table^ff)&(ce?65535:~cfg[33]);
        if(clear && (count || !(cfg[37]&512))) {counter=0;++clear_hit;}
        else if(count && !tc) {counter=(counter+1)&15;++step_hit;}
        else if(count && !(cfg[37]&256)) {counter=0;++wrap_hit;}
        else if(count) ++sat_hit;
        else ++idle_hit;
        return out;
    }

    W replacement(U x,const W *cfg) {
        bool data=x&1, rising=(x&2)&&!(prev&2), tx=x&16, half=x&64, active=x&128;
        unsigned next=0, y=0;
        switch(cfg[0]&7) {
        case 0: break; // UART and I2C examples use thread actions only
        case 1: // bench SPI
            y=tx+2*(active&&!half)+16*data+32*((ff&3)==2);
            next=((ff<<1)|(active&&half))&3;
            break;
        case 2: // shared timer, arbitration, early end
            y=tx+16*data+32*bool(x&256)+64*bool(x&4)+128*rising+
              256*bool(x&8)+1024*data+2048*bool(x&256)+4096*bool(x&8);
            break;
        case 3: // external clock, ALIGN
            y=tx+16*data+32*rising+128*bool(x&4)+256*rising+512*bool(x&8);
            break;
        default:
            unsigned mix=(x^(x>>4)^cfg[1]^((ff<<3)|(ff>>10)))&8191;
            next=(mix&cfg[2])|(ff&~cfg[2]);
            y=(mix&cfg[3])|(ff&~cfg[3]);
        }
        ff=next;
        return y;
    }
    static W tick(void *ctx,U x,uint8_t en,const W *cfg,uint8_t reset) {
        auto &f=*static_cast<Logic*>(ctx);
        if(reset) {f={};return 0;}
        f.input=x;
        if(!en) f.ff=f.counter=f.output=0;
#ifdef ALT
        else f.output=f.replacement(x,cfg);
#else
        else f.output=f.real(x,cfg);
#endif
        f.prev=x&3;
        return f.output;
    }
};
