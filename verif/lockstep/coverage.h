struct Counts {
    using Count=uint64_t;
    Count options[16][16]{}, err[16]{}, err2[6]{};
#define BINS(X) \
 X(pin_collision) X(priority_now) X(priority_pending) X(priority_level) X(raise_clear) X(stale) X(stale_due) \
 X(fire) X(replace) X(drop_sync) X(drop_at) X(halt_pending) X(deny_pending) X(exact) X(schedule) X(late) \
 X(wait) X(grant_at_deadline) X(late_grant) X(late_after_drop) X(host_busy) X(host_bypass) X(cancel) X(drop) X(timeout) X(herr) X(abort) \
 X(div_active) X(div_idle) X(div_rx) X(div_txsync) X(div_on_end) \
 X(div_rc_above) X(div_rc_below) X(div_tc_above) X(div_tc_below) X(tx_midbit) X(rx_size_new) X(rx_size_hold) X(rx_normal_end) X(flush_write) X(flush_active) X(txs_stall) X(cut_partial) \
 X(tx_disabled) X(flush) X(clear_full) X(load) X(load_more) X(load_crc_low) X(load_crc_high) \
 X(msb) X(lsb) X(tx_active) X(tx_step) X(tx_end) X(tx_stall) X(tx_last) X(underrun) X(idle_tag) \
 X(write_off) X(write_full) X(write_free) X(refill) X(txsync_wait) X(txsync_load) X(cfg_busy) \
 X(rx_reset) X(rx_timer) X(restart) X(rx_end) X(hunt_wait) X(hunt_bit) X(hunt_hit) X(hunt_miss) \
 X(rx_shift) X(rx_insert) X(rx_hold) X(rx_done) X(rx_more) X(cut_valid) X(cut_early) X(cut_empty) \
 X(overrun) X(read_full) X(read_done) X(ev0) X(ev1) X(crc_write) X(crc_sync) X(crc_shift) X(crc_xor) X(crc_hold)
#define DECL(x) Count x{};
    BINS(DECL)
#undef DECL
    void instruction(W x) {
        int op=x>>12, k=0;
        switch(op) {
        case 0:case 15:k=x>>8&15;break;
        case 1:case 2:case 13:k=x>>8&1;break;
        case 3:k=x&15;break;
        case 4:case 5:case 14:k=x>>9&7;break;
        case 6:case 7:case 8:k=x>>4&15;break;
        case 9:k=x>>5&7;break;
        case 10:k=x>>7&3;break;
        case 11:case 12:k=(x>>6&7)==7 ? 7+(x>>4&3) : (x>>6&7);break;
        }
        options[op][k]++;
    }
    void dump(std::ostream &o) {
#define SHOW(x) o<<#x<<" "<<x<<"\n";
        BINS(SHOW)
#ifndef ALT
        for(int i=0;i<80;i++) {
            int n=(i>=64&&i<77&&i!=68)?8:16;
            for(int j=0;j<n;j++)
                o<<"route."<<i<<"."<<j<<" "<<Logic::routes[i][j]<<"\n";
        }
        SHOW(Logic::clear_hit) SHOW(Logic::step_hit) SHOW(Logic::wrap_hit) SHOW(Logic::sat_hit) SHOW(Logic::idle_hit)
#endif
#undef SHOW
        int width[]={16,2,2,16,8,8,16,16,16,8,4,11,11,2,8,16};
        for(int op=0;op<16;op++)for(int k=0;k<width[op];k++)
            o<<"op."<<op<<"."<<k<<" "<<options[op][k]<<"\n";
        for(int i=0;i<16;i++)o<<"err."<<i<<" "<<err[i]<<"\n";
        for(int i=0;i<6;i++)o<<"err2."<<i<<" "<<err2[i]<<"\n";
    }
    void sample(Vcore___024root &r,int c,const quartet::Model &m,q_input req) {
        int t=m.time&3;
        auto &a=m.c[c];
        if(RTL_exec){
            instruction(RTL_ins);
            wait+=!RTL_done;
            stale_due+=a.t[t].stale && RTL_due;
            bool timed=(RTL_ins>>12==6&&(RTL_ins&64))||(RTL_ins>>12==8&&(RTL_ins&32));
            if(timed) {
                if(RTL_act_set) ++schedule;
                else if(a.t[t].deadline==W(m.time)&&!a.t[t].stale) ++exact;
                else ++late;
            }
        }
        stale+=!!RTL_stale;
        if(req.valid&&req.cluster==c) {
            host_busy+=!RTL_host_gnt;
            host_bypass+=RTL_host_gnt&&RTL_exec&&(RTL_ins>>12==11||RTL_ins>>12==12);
        }
        if(RTL_err_raise)for(int i=0;i<16;i++)err[i]+=RTL_err_raise>>i&1;
        if(RTL_err2_raise)for(int i=0;i<6;i++)err2[i]+=RTL_err2_raise>>i&1;
        int raised=RTL_mail_set|RTL_signal_set|RTL_cross|(RTL_lu_raise<<8);
        int clear=RTL_flags_clear|RTL_mail_taken|(RTL_lu_taken<<8)|((RTL_rxd_read&1)<<9)|((RTL_rxd_read&2)<<12);
        raise_clear+=!!(raised&clear);
        int used=0, high=0, driven=0;
        if(RTL_pending)for(int j=0;j<4;j++) if(a.t[j].pending.valid) {
            int p=a.t[j].pending.pin;
            if(RTL_fire>>j&1) {
                ++fire;
                int bit=1<<p;
                if((RTL_deny_timed>>(4*c+j))&1) ++deny_pending;
                else {
                    if(used&bit) {++priority_pending;++pin_collision;}
                    if((RTL_now_mask>>(16*c))&bit) {++priority_now;++pin_collision;}
                    // The one that loses would leave a mark if the two were joined.
                    const auto &act=a.t[j].pending;
                    if((used&bit)&&((act.level&&!(high&bit))||(act.enable&&!(driven&bit)))) ++priority_level;
                    if(!(used&bit)) {high|=act.level?bit:0;driven|=act.enable?bit:0;}
                    used|=bit;
                }
            } else if(t==j&&RTL_act_set) ++replace;
            else if(t==j&&RTL_exec&&RTL_ins>>12==10&&(RTL_ins>>7&3)==1) ++drop_sync;
            else if(t==j&&RTL_exec&&RTL_ins>>12==10&&(RTL_ins>>7&3)==2) ++drop_at;
            else if(req.valid&&req.cluster==c&&req.write&&req.address==0x600&&!(req.data>>j&1)) ++halt_pending;
        }
        for(int u=0;u<2;u++){
            auto &b=a.lu[u];
            int x=RTL_fab_in,y=RTL_fab_out;
            if(req.valid&&req.cluster==c&&req.write&&(RTL_host_gnt>>c&1)&&
               req.address==0x406+256*u&&!b.cfg_busy) {
                // A DIV write that is taken, and what the timers were doing.
                const int last=(req.data-1)&4095;
                (b.tact?div_active:div_idle)++;
                div_rx+=b.ron&&!b.hunt&&b.rcnt;
                const bool follow=b.ctrl&4096;
                div_txsync+=follow&&(b.tact||b.tfull);
                div_on_end+=b.rc==((b.div-1)&4095)||(x&32);
                (b.rc>last?div_rc_above:div_rc_below)++;
                if(b.tact&&!follow) (b.tc>last?div_tc_above:div_tc_below)++;
            }
            bool tx=b.ctrl&1, align=(y&128)&&(b.ctrl&64), sync=b.ctrl&4096;
            bool valid=y&32, cut=y&4096, end=x&32, stall=y&64;
            flush_active+=align&&b.tact;
            flush_write+=align&&tx&&RTL_txd_we;
            txs_stall+=sync&&tx&&!align&&end&&stall;
            if(!tx) ++tx_disabled;
            if(align) ++flush;
            if(!tx||align) clear_full+=b.tfull;
            else if(RTL_load) {
                ++load; load_more+=b.tact;
                if(b.tctl&256) ((b.tctl&512)?load_crc_high:load_crc_low)++;
                ((b.ctrl&4)?msb:lsb)++;
                txsync_load+=sync;
            } else if(b.tact) {
                ++tx_active;tx_midbit+=!end;
                if(end) {
                    ++tx_end;
                    if(stall) ++tx_stall;
                    else if(b.tcnt) ++tx_step;
                    else {++tx_last;underrun+=b.tmore;}
                }
            } else txsync_wait+=sync&&b.tfull;
            idle_tag+=!b.tact&&!RTL_load;
            if(RTL_txd_we) {
                if(!tx) ++write_off;
                else if(RTL_load) ++refill;
                else if(b.tfull&&!align) ++write_full;
                else ++write_free;
            }
            cfg_busy+=RTL_cfg_lost_word;
            if(y&128) ++restart;
            else if(x&512) ++rx_end;
            else ++rx_timer;
            if(!b.ron||align) ++rx_reset;
            else if(b.hunt) {
                if(!valid) ++hunt_wait;
                else if(b.rcnt<7) ++hunt_bit;
                else (RTL_sync_match?hunt_hit:hunt_miss)++;
            } else {
                (b.rcnt?rx_size_hold:rx_size_new)++;
                rx_normal_end+=valid&&!cut&&RTL_rx_done;
                cut_partial+=cut&&valid&&!(x&4096);
                if(valid) ((b.ctrl&4)?rx_shift:rx_insert)++;
                else ++rx_hold;
                if(cut) (valid?cut_valid:b.rcnt?cut_early:cut_empty)++;
                if(RTL_rx_done){
                    ++rx_done;
                    overrun+=b.rfull&&!RTL_read_rx;
                    read_done+=RTL_read_rx;
                } else ++rx_more;
            }
            read_full+=RTL_read_rx&&b.rfull;
            ev0+=!!((y>>8)&~b.ev&1);
            ev1+=!!((y>>8)&~b.ev&2);
            if(RTL_crcl_we) ++crc_write;
            else if((b.ctrl&16)&&b.hunt&&!b.tact) ++crc_sync;
            else if(y&2048) (((b.crc>>31)^(y>>10))&1?crc_xor:crc_shift)++;
            else ++crc_hold;
        }
    }
};
