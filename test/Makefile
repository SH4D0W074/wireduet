# WireDuet public-pin smoke test for Tiny Tapeout
SIM ?= icarus
FST ?= -fst
TOPLEVEL_LANG ?= verilog
COCOTB_TOPLEVEL = tb
COCOTB_TEST_MODULES = test
SRC_DIR = $(abspath ../src)
export PYTHONPATH := $(abspath ..):$(PYTHONPATH)
export PYTHONDONTWRITEBYTECODE := 1

ifneq ($(GATES),yes)
SIM_BUILD = sim_build/rtl
PROJECT_SOURCES = bridge_capture.v bridge_crc8.v bridge_engine.v bridge_fifo.v \
                  bridge_gpio.v bridge_pair.v bridge_spi.v bridge_store.v tt_um_sh4d0w074_wireduet.v
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))
else
SIM_BUILD = sim_build/gl
COMPILE_ARGS += -DGL_TEST -DFUNCTIONAL -DSIM
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
CELL_DIR ?= $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog
IO_MODEL ?= $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
VERILOG_SOURCES += $(IO_MODEL)
VERILOG_SOURCES += $(wildcard $(CELL_DIR)/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(CELL_DIR)/$(PDK_CELL_PREFIX)_stdcell.v
# Tiny Tapeout supplies this file during the post-route gate-level test.
GATE_LEVEL_NETLIST ?= $(CURDIR)/gate_level_netlist.v
VERILOG_SOURCES += $(GATE_LEVEL_NETLIST)
endif

COMPILE_ARGS += -I$(SRC_DIR)
VERILOG_SOURCES += $(CURDIR)/tb.v
include $(shell cocotb-config --makefiles)/Makefile.sim
