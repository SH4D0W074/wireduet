PYTHON ?= python3
YOSYS ?= yosys
IHP_STDCELL ?= $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell
IHP_DIR := $(abspath $(IHP_STDCELL))
LIB := $(IHP_DIR)/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib
MODELS := $(IHP_DIR)/verilog/sg13cmos5l_udp.v:$(IHP_DIR)/verilog/sg13cmos5l_stdcell.v
RTL := src/*.v

# Fold continuations here so Yosys receives a single line on every shell.
SYNTH_PAIR := read_verilog $(RTL); synth -top bridge_pair -flatten; \
    check -assert; stat; write_verilog -noattr bridge/build/pair.v
MAP_IHP = read_liberty -lib "$(LIB)"; synth -top $(1) -flatten -noabc; \
    dfflibmap -liberty "$(LIB)"; abc -liberty "$(LIB)" -constr bridge/ihp.constr; \
    clean; check -assert; stat -liberty "$(LIB)";
MAP_PAIR := read_verilog $(RTL); $(call MAP_IHP,bridge_pair) \
    write_verilog -noattr -noexpr bridge/build/ihp_pair.v
MAP_CHIP = read_verilog $(RTL); \
    chparam -set ENABLE_CRC $(subst chip-,,$@) tt_um_sh4d0w074_wireduet; \
    $(call MAP_IHP,tt_um_sh4d0w074_wireduet) write_json bridge/build/$@.json; \
    write_verilog -noattr -noexpr bridge/build/$@.v

.PHONY: test require-sim waves synth gates ihp-synth ihp-gates chip-0 chip-1 compare chip-gates chip-gates-no-crc chip-waves

test: require-sim
	cd .. && BRIDGE_NETLIST= BRIDGE_CHIP= BRIDGE_EXPECT_CRC=1 $(PYTHON) -m unittest discover -s bridge -v

require-sim:
	@command -v iverilog >/dev/null && command -v vvp >/dev/null || \
	    { echo "Install Icarus Verilog and put iverilog and vvp on PATH"; exit 1; }

waves: require-sim
	mkdir -p build
	cd .. && BRIDGE_NETLIST= BRIDGE_VCD=bridge/build/uart_spi.vcd \
	    $(PYTHON) -m unittest bridge.test_pair_rtl.PairRTLTests.test_uart_to_spi -v

synth:
	mkdir -p build
	cd .. && $(YOSYS) -ql bridge/build/synth.log -p '$(SYNTH_PAIR)'

gates: require-sim synth
	cd .. && BRIDGE_NETLIST=bridge/build/pair.v BRIDGE_CELL_MODELS= \
	    $(PYTHON) -m unittest bridge.test_pair_rtl -v

ihp-synth:
	@test -f "$(LIB)" || { echo "Set IHP_STDCELL to the sg13cmos5l_stdcell directory"; exit 1; }
	mkdir -p build
	cd .. && $(YOSYS) -ql bridge/build/ihp.log -p '$(MAP_PAIR)'
	grep 'Chip area' build/ihp.log

ihp-gates: require-sim ihp-synth
	cd .. && BRIDGE_NETLIST=bridge/build/ihp_pair.v BRIDGE_CELL_MODELS="$(MODELS)" \
	    $(PYTHON) -m unittest bridge.test_pair_rtl -v

# Map the same top with the optional CRC logic removed (0) and included (1).
chip-0 chip-1:
	@test -f "$(LIB)" || { echo "Set IHP_STDCELL to the sg13cmos5l_stdcell directory"; exit 1; }
	mkdir -p build
	cd .. && $(YOSYS) -ql bridge/build/$@.log -p '$(MAP_CHIP)'
	grep 'Chip area' build/$@.log

compare: chip-0 chip-1
	$(PYTHON) timing.py "$(LIB)" build/chip-0.json build/chip-1.json --period 16.666

chip-gates: chip-1
chip-gates-no-crc: chip-0
chip-gates chip-gates-no-crc: require-sim
	cd .. && BRIDGE_CHIP=bridge/build/$(filter chip-%,$^).v BRIDGE_CELL_MODELS="$(MODELS)" \
	    BRIDGE_EXPECT_CRC=$(subst chip-,,$(filter chip-%,$^)) \
	    $(PYTHON) -m unittest bridge.test_chip_rtl bridge.test_uart_grant bridge.test_engine_rates -v

chip-waves: require-sim
	mkdir -p build
	cd .. && BRIDGE_CHIP= BRIDGE_CHIP_VCD=bridge/build/uart_i2c.vcd \
	    $(PYTHON) -m unittest bridge.test_chip_rtl.ChipTests.test_protocol_switch -v
