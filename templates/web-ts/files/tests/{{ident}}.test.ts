import { describe, expect, it } from "vitest";
import { greet } from "../src/{{ident}}";

describe("greet", () => {
    it("greets by name", () => {
        expect(greet("Ada")).toBe("Hello, Ada!");
    });
});
