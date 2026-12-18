-- Finds modules in src/ when run from the project folder (make run)
package.path = "src/?.lua;" .. package.path

local lib = require("{{ident}}")

print(lib.greet("{{name}}"))
