"""One map from harness names to core hierarchy. Emit Verilator visibility and C++ accessors."""
import pathlib
import sys
out = pathlib.Path(sys.argv[1])
n = int(sys.argv[2])
alt = sys.argv[3] == 'alt'
cpp = (out/'rtl.h').open('w')
cfg = (out/'keep.vlt').open('w')
print('`verilator_config', file=cfg)
def export(module, hierarchy, fields):
    for field in fields.split():
        name, _, alias = field.partition(':')
        print(f'public_flat_rd -module "{module}" -var "{name}"', file=cfg)
        def path(c, u):
            x = hierarchy.format(c=c,u=u) + '.' + name
            if sys.argv[3]=='fast':
                x='fixture.dut'+x[4:]
            return 'r.' + x.replace('.', '__DOT__').replace('[','__BRA__').replace(']','__KET__')
        def cluster(c):
            if '{u}' in hierarchy:
                return f'(u ? {path(c,1)} : {path(c,0)})'
            return path(c,0)
        expr = cluster(0)
        if '{c}' in hierarchy and n==2:
            expr = f'(c ? {cluster(1)} : {expr})'
        print(f'#define RTL_{alias or name} ({expr})', file=cpp)
cl = 'core.g_cluster[{c}].u_cluster'
lu = cl+'.g_lu[{u}].u_lu'
export('core', 'core', 'now high_late host_req host_sel host_gnt host_rdata pin_we pin_addr pin_data now_mask deny_now deny_timed')
export('host_regs', 'core.u_host.u_regs', 'sum_q:sum herr_q:herr')
export('host_req', 'core.u_host.u_req', 'ready_q:read_ready')
export('pins', 'core.u_pins', 'cfg_group cfg_cluster cfg_source cfg_line cfg_mode cfg_invert')
export('cluster',cl,'pc flags host_event:hev data_we data_addr prog_we prog_addr timed_fire_o:fire lu_raise flags_clear mail_set rxd_read')
export('cluster_regs',cl+'.u_regs','err_q:err err2_q:err2 irqen group_word:group memgrp_word:memgrp run_q:run err_raise err2_raise')
export('cluster_flags',cl+'.u_flags','lu_taken mail_taken signal_set other_set_i:cross')
for mem in ['data','prog']:
    export('sram_1024x16',cl+'.u_'+mem+'_mem','mem:'+mem)
export('seq',cl+'.u_seq','exec x_instr_q:ins z_q:z n_q:n stale_q:stale lag0_q lag1_q lag2_q lag3_q done act_set due')
export('seq_regs',cl+'.u_seq.u_regs','place0_q written place2_q place3_q')
export('seq_timed',cl+'.u_seq.u_timed','valid_q:pending pin_q:pin level_q:level enable_q:enable')
export('lu',lu,'ctrl txc div_cfg:div mid sync_pat:sync psel poly seed crc cap_q:cap fab_in fab_out fab_cfg_we cfg_data ev_prev_q:ev line_late_q:line_late txd_we crcl_we cfg_lost_word rxd_read:read_rx')
export('lu_regs',lu+'.u_regs','cfg_busy_q:cfg_busy')
export('lu_tx',lu+'.u_tx','tbuf_q:tbuf tctl_q:tctl tfull_q:tfull tact_q:tact tsh_q:tsh tpos_q:tpos tflip_q:flip cnt_tx_bit_q:tcnt tag_q:tag tmore_q:tmore cnt_tx_clk_q:tc load')
export('lu_rx',lu+'.u_rx','ron_q:ron hunt_q:hunt rsh_q:rsh rxd_q:rxd rlen_q:rlen rnb_q:rnb rfull_q:rfull cnt_rx_clk_q:rc cnt_rx_bit_q:rcnt done:rx_done sync_match')
if alt:
    export('lu_fabric',lu+'.u_fabric','q:ff prev')
else:
    export('lu_fabric',lu+'.u_fabric','elem_q:ff cnt_q:counter pin_q:prev')
