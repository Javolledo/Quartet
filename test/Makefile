# The CI workflow supplies python3, Icarus and (for gates) a Ciel PDK.
PYTHON ?= $(if $(wildcard ../.venv/bin/python),../.venv/bin/python,python3)
export PYTHONDONTWRITEBYTECODE := 1
export CHIP := $(if $(filter yes,$(GATES)),gates,rtl)
export REPEAT ?= 1
.PHONY: all clean
all:
	$(PYTHON) ../verif/bench/run.py --results results.xml
	$(PYTHON) -m cocotb_tools.check_results results.xml

clean:
	rm -f results.xml tb.vcd tb.fst
