setup:
	npm install

build:
	npm run build

run:
	npm run dev

test:
	npm test

fmt:
	npm run fmt

clean:
	$(call rm_rf,dist)
