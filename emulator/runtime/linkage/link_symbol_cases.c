int versioned_export(void) {
    return 1;
}

int weak_export(void) __attribute__((weak));
int weak_export(void) {
    return 2;
}

int old_impl(void) {
    return 3;
}

__asm__(".symver old_impl, old_symbol@LIB_1.0");

int new_symbol(void) {
    return 4;
}
