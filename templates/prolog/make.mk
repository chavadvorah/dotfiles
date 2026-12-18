build:
	swipl -g halt src/{{ident}}.pl

run:
	swipl src/main.pl

test:
	swipl -g run_tests -t halt tests/test_{{ident}}.pl

fmt:
	@echo "no formatter set up for Prolog"
