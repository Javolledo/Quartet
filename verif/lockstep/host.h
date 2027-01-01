// The SPI monitor samples the controller pins. No decoder or pending bits from the DUT.
struct Port {
    bool check_hold{}, stale_response{}, sck{}, command=true, write{}, herr{}, ready{}, late{};
    unsigned hold{}, index{}, target{}, addr{}, miso{}, meaningful{};
    W held_addr{},held_data{},shift{}, sum{}, last{}, answer{};
    q_input pending{}, response{};
    unsigned cancelled{}, dropped{}, missed{};
    unsigned grant_at_deadline{}, late_grant{}, late_after_drop{};
    bool skipped{};
    W local(unsigned a) const {
        switch(a) {
        case 0:return 0x5112;
        case 1:return 256+NC;
        case 2:return sum;
        case 3:return herr;
        default:return 0;
        }
    }
    template<class Check>
    q_input step(Vcore &d, Vcore___024root &r, const quartet::Model &m, Check check) {
        if(meaningful) check("miso",d.host_miso_o,miso>>15);
        // A late answer may update the last word. It cannot satisfy a new
        // read slot, even if the two slots would return identical MISO bits.
        check("host.read_ready",RTL_read_ready,ready);
        if(response.valid) {
            check("host.rdata",W(RTL_host_rdata>>(16*response.cluster)),answer);
            last=answer;
            ready=!stale_response;
            response={};
        }
        // Section 12. A grant at c leaves c+1 and c+2 unavailable.
        q_input req=hold ? q_input{} : pending;
        if(hold) {
            --hold;
            if(check_hold) {
                check("hold.address",RTL_host_req>>16&4095,held_addr);
                check("hold.data",W(RTL_host_req),held_data);
            }
        }
        bool cluster=req.valid && req.cluster<NC;
        check("request.valid",RTL_host_req>>29,cluster);
        check("request.select",RTL_host_sel,cluster ? 1<<req.cluster : 0);
        unsigned grant=0;
        if(cluster) {
            check("request.write",(RTL_host_req>>28)&1,req.write);
            check("request.address",(RTL_host_req>>16)&4095,req.address);
            if(req.write) check("request.data",W(RTL_host_req),req.data);
            auto &a=m.c[req.cluster];
            unsigned t=m.time&3, op=a.fetched[0].word>>12;
            bool busy=(a.run>>t&1)&&a.fetched[0].valid&&(op==11||op==12);
            bool free=(req.address>>10)==2 ? !(a.run>>(t^2)&1) :
                      (!busy || (req.write && req.address>>8==6));
            grant=unsigned(free)<<req.cluster;
            // Deliver the actual wires, including an unserved request.
            req.address=(RTL_host_req>>16)&4095;
            req.write=(RTL_host_req>>28)&1;
            req.data=RTL_host_req;
            req.cluster=RTL_host_sel>>1;
        }
        check("grant",RTL_host_gnt,grant);
        bool pin=req.valid&&req.write&&req.cluster==7&&req.address>=16&&req.address<30;
        check("pin.we",RTL_pin_we,pin);
        if(pin) {
            check("pin.addr",RTL_pin_addr,req.address-16);
            check("pin.data",RTL_pin_data,req.data);
        }
        if(req.valid && (!cluster || grant)) {
            hold=2;
            check_hold=cluster||pin;
            held_addr=req.address;
            held_data=RTL_host_req;
            if(req.write) {
                if(req.cluster==7&&req.address==2) sum=req.data;
                else sum+=req.data;
                if(req.cluster==7&&req.address==3&&(req.data&1)) herr=false;
            } else {
                response=req;
                stale_response=late;
                late_grant+=late;
                late_after_drop+=late&&skipped;
            }
            pending={};
        }
        bool edge=d.host_sck_i&&!sck;
        sck=d.host_sck_i;
        if(d.host_cs_n_i) {
            command=true;
            index=meaningful=0;
        } else if(edge) {
            if(meaningful) {--meaningful; miso=W(miso<<1);}
            shift=(shift<<1)|d.host_mosi_i;
            auto error=[&](){herr=true; req.dropped|=Q_HOST_ERROR;};
            if(command) {
                if(index==15) {
                    if(pending.valid) {
                        ++cancelled;
                        if(pending.write) error();
                    }
                    pending={};
                    command=false;
                    write=shift>>15;
                    target=(shift>>12)&7;
                    addr=shift&4095;
                    ready=false;
                    late=true;stale_response=true;
                    req.dropped|=Q_NEW_COMMAND;
                }
            } else {
                if(index==(write?15:0)) {
                    if(pending.valid) {error();++dropped;skipped=true;}
                    else if(!write && target>=NC) {
                        last=target==7 ? local(addr) : 0;
                        ready=true;
                    } else {
                        pending={0,W(addr),shift,1,B(write),B(target),0};
                        late=false;skipped=false;
                    }
                    addr=(addr+1)&4095;
                }
                if(!write&&index==15) {
                    grant_at_deadline+=response.valid&&!stale_response;
                    if(!ready) {++missed;error();late=true;stale_response=true;}
                    miso=last;
                    meaningful=16;
                    ready=false;
                }
            }
            index=(index+1)&15;
        }
        req.pins=d.pin_i;
        return req;
    }
};
