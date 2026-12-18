build:
	$(if $(wildcard build/debug/CMakeCache.txt),,cmake --preset debug)
	cmake --build --preset debug

run: build
	./build/debug/{{ident}}$(EXE)

test: build
	ctest --preset debug

fmt:
	clang-format -i $(wildcard src/*.c src/*.h tests/*.c)

clean:
	$(call rm_rf,build)

release:
	cmake --preset release
	cmake --build --preset release
