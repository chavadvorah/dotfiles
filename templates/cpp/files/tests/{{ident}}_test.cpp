#include <iostream>

#include "{{ident}}.hpp"

namespace {
int failures = 0;
}

// Counts a failed check and says where it was; the test keeps going.
#define CHECK(cond)                                                                                \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            std::cerr << __FILE__ << ":" << __LINE__ << ": CHECK failed: " #cond "\n";             \
            ++failures;                                                                            \
        }                                                                                          \
    } while (0)

int main() {
    CHECK({{ident}}::add(2, 3) == 5);
    CHECK({{ident}}::add(-1, 1) == 0);
    CHECK({{ident}}::greeting("Ada") == "Hello, Ada!");

    if (failures == 0) {
        std::cout << "all tests passed\n";
    }
    return failures != 0;
}
