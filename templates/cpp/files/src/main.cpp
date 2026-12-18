#include <iostream>

#include "{{ident}}.hpp"

int main() {
    std::cout << {{ident}}::greeting("{{name}}") << " 2 + 3 = " << {{ident}}::add(2, 3) << '\n';
    return 0;
}
