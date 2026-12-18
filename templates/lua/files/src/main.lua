-- Finds modules in src/ when run from the project folder (make run)
package.path = "src/?.lua;" .. package.path

local {{ident}} = require("{{ident}}")

print({{ident}}.greet("{{name}}"))
