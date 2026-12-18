setup:
	luarocks install --local busted

build:
	luac -p $(wildcard src/*.lua)

run:
	lua src/main.lua

test:
	busted

fmt:
	@echo "no formatter set up for Lua (StyLua is a common choice)"
