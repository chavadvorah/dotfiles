#include <stdio.h>

#include "{{ident}}.h"

int main(void) {
    printf("Hello from {{name}}! 2 + 3 = %d\n", {{ident}}_add(2, 3));
    return 0;
}
