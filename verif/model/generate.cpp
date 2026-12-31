#include "quartet.h"
#include <random>

// 16 straight-line blocks per page. r5 is reserved for bounded waits.
// Short forward branches cannot skip the setup of a wait. No dependence on
// uninitialised memory, flags, input traffic or subsequent host intervention.
extern "C" void q_generate(uint32_t seed,unsigned cluster,uint16_t *program,uint16_t *data) {
    std::mt19937 rng(seed ^ (0x9e3779b9u*cluster));
    auto pick=[&](unsigned n){ return rng()%n; };
    for (unsigned i=0;i<1024;i++) data[i]=rng();
    for (unsigned t=0;t<4;t++) {
        auto p=program+t*256;
        for (int b=0;b<16;b++) {
            unsigned pin=pick(14)<<8, d=pick(5)<<9, off=pick(64);
            unsigned pair=1u<<pick(8);
            *p++=0x1c00|pick(256);
            *p++=0x1d00|pick(256);
            *p++=0xc180|d|off;
            *p++=0xb180|(pick(8)<<9)|off;
            *p++=0x1a00|pick(24);
            *p++=0xaa80;
            *p++=0x6040|pin|(pick(2)<<7);
            // Sequence draws explicitly for reproducibility across compilers.
            auto transfer=[&](unsigned op) {
                unsigned mode=pick(8)<<4;
                return op|pin|mode|pick(14);
            };
            *p++=pick(2)?(0x8020|pin|((1+pick(3))<<6)):transfer(0x7000);
            *p++=pick(2)?(0x9040|pin|(pick(2)<<7)):(0xf900|(pick(2)<<9)|pair);
            *p++=0xaa00;
            *p++=pick(3)?(0x0100|pair):(0x0300|pair);
            *p++=0x0200|(1+pick(3));
            unsigned src=pick(8)<<6;
            *p++=0x3000|d|src|pick(15);
            *p++=0x4002|((1+pick(6))<<9);
            *p++=pick(2)?0xcdec:(0x2000|d|pick(256));
            if (b==15) *p++=0x4101; // -255
            else switch(pick(6)) {
            case 0: *p++=0xc1c0|d; break;
            case 1: *p++=0xb1d4|d; break;
            case 2: *p++=0xfe00|pair; break;
            case 3: *p++=0x8000|(pick(16)<<8)|0xc0; break;
            case 4: *p++=transfer(0x6000); break;
            default: *p++=0xd000|d|pick(512); break;
            }
        }
    }
}
