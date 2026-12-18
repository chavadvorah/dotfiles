FPC_FLAGS := -Fusrc -FUbuild/units -FEbuild -vewn

build:
	$(call mkdir_p,build/units)
	fpc $(FPC_FLAGS) src/{{ident}}.pas

run: build
	./build/{{ident}}$(EXE)

test:
	$(call mkdir_p,build/units)
	fpc $(FPC_FLAGS) tests/test_{{ident}}.pas
	./build/test_{{ident}}$(EXE)

fmt:
	@echo "no formatter set up for Pascal"

clean:
	$(call rm_rf,build)
