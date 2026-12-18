SRC := $(wildcard src/*.v)
TB := tests/tb_{{ident}}.v

build:
	$(call mkdir_p,build)
	iverilog -g2012 -Wall -o build/tb_{{ident}}.vvp $(SRC) $(TB)

test: build
	vvp -n build/tb_{{ident}}.vvp

run: test

lint:
	verilator --lint-only -Wall $(SRC)

fmt:
	verible-verilog-format --inplace $(SRC) $(TB)

clean:
	$(call rm_rf,build)
