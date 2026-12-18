setup:
	go mod download

build:
	go build -o build/{{ident}}$(EXE) .

run:
	go run .

test:
	go test ./...

fmt:
	gofmt -w .

clean:
	$(call rm_rf,build)
