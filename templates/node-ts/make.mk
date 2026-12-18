setup:
	npm install

build:
	npm run build

run: build
	node dist/index.js

test:
	npm test

fmt:
	npm run fmt

clean:
	$(call rm_rf,dist)
