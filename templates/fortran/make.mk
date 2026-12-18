build:
	fpm build

run:
	fpm run

test:
	fpm test

fmt:
	@echo "no formatter set up for Fortran (fprettify is a common choice)"

clean:
	fpm clean --all
