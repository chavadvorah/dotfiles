local {{ident}} = require("{{ident}}")

describe("{{ident}}", function()
    it("greets by name", function()
        assert.are.equal("Hello, Ada!", {{ident}}.greet("Ada"))
    end)
end)
