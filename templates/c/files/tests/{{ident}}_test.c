#include <stdio.h>

#include "{{ident}}.h"

static int failures = 0;

/* Counts a failed check and says where it was; the test keeps going. */
#define CHECK(cond)                                                                                \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            fprintf(stderr, "%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #cond);               \
            failures++;                                                                            \
        }                                                                                          \
    } while (0)

int main(void) {
    CHECK({{ident}}_add(2, 3) == 5);
    CHECK({{ident}}_add(-1, 1) == 0);

    if (failures == 0) {
        printf("all tests passed\n");
    }
    return failures != 0;
}
