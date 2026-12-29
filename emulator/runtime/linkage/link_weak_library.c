extern int optional_symbol(void) __attribute__((weak));

int probe_weak(void) {
    if (optional_symbol) {
        return optional_symbol();
    }
    return 10;
}
