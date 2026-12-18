import assert from "node:assert/strict";
import { test } from "node:test";
import { greet } from "../src/{{ident}}.js";

test("greet greets by name", () => {
    assert.equal(greet("Ada"), "Hello, Ada!");
});
