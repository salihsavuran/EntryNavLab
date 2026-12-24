// Freestanding entry, with a real versioned, dynamically resolved glibc call.
extern const char *gnu_get_libc_version(void);
extern long write(int, const void *, unsigned long);
extern void _exit(int) __attribute__((noreturn));
void _start(void) {
    const char *v = gnu_get_libc_version();
    unsigned n = 0;
    while (v[n]) ++n;
    write(1, "GLIBC ", 6);
    write(1, v, n);
    write(1, "\n", 1);
    _exit(0);
}
