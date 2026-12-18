local lib = require("{{ident}}")

describe("{{ident}}", function()
    it("greets by name", function()
        assert.are.equal("Hello, Ada!", lib.greet("Ada"))
    end)
end)
