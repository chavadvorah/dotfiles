DB := build/{{ident}}.db
MIGRATIONS := $(sort $(wildcard db/migrations/*.sql))
TESTS := $(wildcard tests/*.sql)

build:
	$(call mkdir_p,build)
	$(call rm_rf,$(DB))
	$(foreach f,$(MIGRATIONS),sqlite3 -bail $(DB) ".read $(f)" && ) sqlite3 -bail $(DB) ".read db/seed.sql"

run: build
	sqlite3 -box $(DB) ".read queries/example.sql"

test: build
	$(foreach f,$(TESTS),sqlite3 -bail $(DB) ".read $(f)" && ) echo "all tests passed"

clean:
	$(call rm_rf,build)
