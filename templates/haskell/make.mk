setup:
	cabal update

build:
	cabal build

run:
	cabal run {{kebab}}

test:
	cabal test

fmt:
	@echo "no formatter set up for Haskell (ormolu is a common choice)"

clean:
	cabal clean
