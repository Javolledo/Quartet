// Each run starts with a fresh model, DUT and pin generator.
// Check all controls before scoring any mutant.
static int campaign(unsigned total) {
    std::vector<unsigned> seeds={0,1000001,1000004,1000003,3,1000002,1000009,1,2,4,5,6,7,9,10,16,24,32,1000014,1000015,1000016};
    unsigned caught=0;
    const char *from=getenv("CAMPAIGN_FROM");
    for(unsigned id=0;id<=total;id=id?id+1:from?std::stoul(from):1) {
        quiet=id!=0;
        auto start=clocks;
        bool hit=false;
        for(auto seed:seeds) {
            try {Test(seed,id).run(generate(seed));}
            catch(Test::Unsafe&){return 2;}
            catch(Failure &f) {
                if(!id)return 1;
                printf("%u\t%u\t%u\t%llu\t%s\n",id,seed,f.clock,
                       (unsigned long long)(clocks-start),f.signal.c_str());
                hit=true; ++caught; break;
            }
        }
        if(!hit)printf("%u\t-\t-\t%llu\t%s\n",id,(unsigned long long)(clocks-start),id?"survived":"control");
        fflush(stdout);
    }
    fprintf(stderr,"%u/%u changes detected\n",caught,total);
    return 0;
}
