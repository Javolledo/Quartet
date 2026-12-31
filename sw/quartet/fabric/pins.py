"""Numbers of the signals between the line unit and the LUT block: the order of fab_in_t and fab_out_t, from bit 0."""
INPUTS = {**{("pin", i): i for i in range(4)}, ("tx_bit", 0): 4, ("tx_end", 0): 5, ("tx_half", 0): 6, ("tx_act", 0): 7,
          ("rx_mid", 0): 8, ("rx_end", 0): 9, ("crc_msb", 0): 10, ("rx_hunt", 0): 11, ("rx_last", 0): 12,
          **{("tag", i): 13 + i for i in range(4)},
          **{("pin_q", i): 17 + i for i in range(2)}}           # made inside the block
OUTPUTS = {**{("line", i): i for i in range(4)}, ("rx_bit", 0): 4, ("rx_valid", 0): 5, ("tx_stall", 0): 6, ("restart", 0): 7,
           ("ev", 0): 8, ("ev", 1): 9, ("crc_bit", 0): 10, ("crc_valid", 0): 11, ("rx_cut", 0): 12}
NAMES = {n: f"{p}[{i}]" if p in ("pin", "tag", "pin_q") else p for (p, i), n in INPUTS.items()}


OUT = {n: f"{p}[{i}]" if p in ("line", "ev") else p for (p, i), n in OUTPUTS.items()}
