#include "{{ident}}.hpp"

namespace {{ident}} {

int add(int a, int b) {
    return a + b;
}

std::string greeting(std::string_view name) {
    return "Hello, " + std::string(name) + "!";
}

} // namespace {{ident}}
