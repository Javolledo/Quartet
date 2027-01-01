# Constraints for the sign-off STA: those of LibreLane, with the slew limits of the libraries.
# Without this file the STA would read pnr.sdc.
source $::env(SCRIPTS_DIR)/base.sdc
# The delays and loads of the ports are the defaults of LibreLane, 20 % of the period and 6 fF, not numbers of the board.
# They decide nothing: each data input goes only to the first flip-flop of a synchroniser, rst_n to the reset synchroniser,
# and each output comes straight from a flip-flop.
