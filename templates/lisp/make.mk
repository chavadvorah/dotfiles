build:
	sbcl --script scripts/build.lisp

run:
	sbcl --script scripts/run.lisp

test:
	sbcl --script scripts/test.lisp

fmt:
	@echo "no formatter for Common Lisp; Neovim's = re-indents"

clean:
	$(call rm_rf,build)
