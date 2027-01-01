# Digilent Arty A7-35T (xc7a35ticsg324-1L). Balls from the constraints of Digilent (Arty-A7-35-Master.xdc) and sheet 8 of
# the schematic, revision E.0. Nothing of the flash, the serial port or the Pmod connectors is here: those balls never drive.
set_property PACKAGE_PIN E3 [get_ports {clk100_i}]
set_property IOSTANDARD LVCMOS33 [get_ports {clk100_i}]
set_property PACKAGE_PIN K13 [get_ports {eth_mdio_io}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_mdio_io}]
set_property PULLTYPE NONE [get_ports {eth_mdio_io}]
set_property PACKAGE_PIN F16 [get_ports {eth_mdc_o}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_mdc_o}]
set_property PACKAGE_PIN G18 [get_ports {eth_ref_clk_o}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_ref_clk_o}]
set_property PACKAGE_PIN C16 [get_ports {eth_rst_n_o}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_rst_n_o}]
set_property PACKAGE_PIN H15 [get_ports {eth_tx_en_o}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_tx_en_o}]

# Configuration straps of the PHY, latched at the end of its reset. Only inputs, without a pull
# COL: address bit 0, pulled up in the PHY
set_property PACKAGE_PIN D17 [get_ports {eth_strap_i[0]}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_strap_i[0]}]
set_property PULLTYPE NONE [get_ports {eth_strap_i[0]}]
# RXD0: address bit 1, pulled down in the PHY, like the next three
set_property PACKAGE_PIN D18 [get_ports {eth_strap_i[1]}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_strap_i[1]}]
set_property PULLTYPE NONE [get_ports {eth_strap_i[1]}]
# RXD1
set_property PACKAGE_PIN E17 [get_ports {eth_strap_i[2]}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_strap_i[2]}]
set_property PULLTYPE NONE [get_ports {eth_strap_i[2]}]
# RXD2
set_property PACKAGE_PIN E18 [get_ports {eth_strap_i[3]}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_strap_i[3]}]
set_property PULLTYPE NONE [get_ports {eth_strap_i[3]}]
# RXD3
set_property PACKAGE_PIN G17 [get_ports {eth_strap_i[4]}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_strap_i[4]}]
set_property PULLTYPE NONE [get_ports {eth_strap_i[4]}]
# CRS: R194 pulls it down
set_property PACKAGE_PIN G14 [get_ports {eth_strap_i[5]}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_strap_i[5]}]
set_property PULLTYPE NONE [get_ports {eth_strap_i[5]}]
# RX_DV: MII or RMII, pulled down in the PHY
set_property PACKAGE_PIN G16 [get_ports {eth_strap_i[6]}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_strap_i[6]}]
set_property PULLTYPE NONE [get_ports {eth_strap_i[6]}]
# RX_ER: auto-MDIX, pulled up in the PHY
set_property PACKAGE_PIN C17 [get_ports {eth_strap_i[7]}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_strap_i[7]}]
set_property PULLTYPE NONE [get_ports {eth_strap_i[7]}]

set_property PACKAGE_PIN H5 [get_ports {led_o[0]}]
set_property IOSTANDARD LVCMOS33 [get_ports {led_o[0]}]
set_property PACKAGE_PIN J5 [get_ports {led_o[1]}]
set_property IOSTANDARD LVCMOS33 [get_ports {led_o[1]}]
set_property PACKAGE_PIN T9 [get_ports {led_o[2]}]
set_property IOSTANDARD LVCMOS33 [get_ports {led_o[2]}]
set_property PACKAGE_PIN T10 [get_ports {led_o[3]}]
set_property IOSTANDARD LVCMOS33 [get_ports {led_o[3]}]
