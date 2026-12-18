import { describe, expect, it } from "vitest";
import { greet } from "../src/{{ident}}.js";

describe("greet", () => {
    it("greets by name", () => {
        expect(greet("Ada")).toBe("Hello, Ada!");
    });
});
