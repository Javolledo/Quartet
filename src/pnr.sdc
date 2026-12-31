# Constraints for placement and routing only: those of LibreLane plus a slew limit for
# every net. The sign-off STA reads signoff.sdc.
source $::env(SCRIPTS_DIR)/base.sdc
set_max_transition 0.45 [current_design]
