setup:
	npm install

build:
	node --check src/index.js

run:
	node src/index.js

test:
	node --test

fmt:
	npx prettier --write .
