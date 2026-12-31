// Keep SPI setup, delays, commands and the pin seed. Delete program words only.
// A program burst with no surviving words disappears as a whole.
using Selection=std::vector<unsigned>;
Script subsequence(const Script &in,const Selection &keep){
    Script out;
    unsigned pos=0, j=0;
    for(auto &tr:in){
        if(!tr.program()){out.push_back(tr);continue;}
        Transfer shorter=tr;
        shorter.data.clear();
        for(W w:tr.data){
            if(j<keep.size()&&keep[j]==pos){shorter.data.push_back(w);++j;}
            ++pos;
        }
        if(!shorter.data.empty())out.push_back(shorter);
    }
    return out;
}
void save(const Script &s,unsigned seed,int fault){
    std::ofstream out("build/reduced.txt");
    out<<NC<<" "<<seed<<" "<<fault<<"\n";
    for(auto &t:s){
        out<<t.delay<<" "<<t.extra<<" "<<t.cut<<" "<<std::hex<<t.addr;
        for(W w:t.data)out<<" "<<w;
        out<<std::dec<<"\n";
    }
    if(!out)throw std::runtime_error("Cannot save reduced script");
}
Script replay(const char *path,unsigned &seed,int &fault){
    Script s;
    std::ifstream in(path);
    int clusters;
    if(!(in>>clusters>>seed>>fault)||clusters!=NC)throw std::runtime_error("Bad replay or cluster count");
    std::string line;
    getline(in,line);
    while(getline(in,line)){
        Transfer t{};
        std::istringstream row(line);
        if(!(row>>t.delay>>t.extra>>t.cut>>std::hex>>t.addr))throw std::runtime_error("Bad SPI transfer");
        W x;
        while(row>>x)t.data.push_back(x);
        s.push_back(t);
    }
    return s;
}
void reduce(const Script &s,unsigned seed,int fault,const Failure &original,bool exact){
    Selection best;
    for(auto &t:s)if(t.program())for(size_t i=0;i<t.data.size();i++)best.push_back(best.size());
    const unsigned size=best.size();
    unsigned trials=0;
    quiet=true;
    auto same=[&](const Selection &keep){
        ++trials;
        Script trial=subsequence(s,keep);
        try {Test(seed,fault).run(trial);}
        catch(Test::Unsafe &){return false;}
        catch(Failure &f){
            if(f.signal==original.signal&&f.cluster==original.cluster&&f.thread==original.thread){
                best=keep;
                save(trial,seed,fault);
                return true;
            }
        }
        return false;
    };
    save(s,seed,fault);
    // Find a small upper bound first. Repeat single deletions to a fixed point.
    for(unsigned chunk=size;chunk;chunk=(chunk==1?0:(chunk+1)/2)){
        for(unsigned i=0;i<best.size();){
            auto v=best;
            v.erase(v.begin()+i,v.begin()+std::min<size_t>(i+chunk,v.size()));
            if(same(v))i=0;
            else i+=chunk;
        }
    }
    if(exact){
        // Failure need not be monotone. Enumerate shorter subsequences of the ORIGINAL.
        Selection v;
        auto search=[&](auto &self,unsigned from,unsigned n)->bool{
            if(!n)return same(v);
            for(unsigned i=from;i+n<=size;i++){
                v.push_back(i);
                if(self(self,i+1,n-1))return true;
                v.pop_back();
            }
            return false;
        };
        for(unsigned n=0;n<best.size();n++)if(search(search,0,n))break;
    }
    quiet=false;
    fprintf(stderr,"%s: %u -> %zu words, %u trials, build/reduced.txt\n",
            exact?"Shortest subsequence":"Deletion minimal",size,best.size(),trials);
    try {Test(seed,fault).run(subsequence(s,best));}
    catch(Failure &){return;}
    throw std::runtime_error("Unstable failure");
}
