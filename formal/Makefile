SBY ?= sby
BLOCKS := fifo gpio store engine pair

.PHONY: all $(BLOCKS) prove cover

all: $(BLOCKS)

$(BLOCKS):
	mkdir -p build
	cd $@ && $(SBY) -f --prefix ../build/$@ $@.sby $(TASKS)

prove cover:
	$(MAKE) all TASKS=$@
