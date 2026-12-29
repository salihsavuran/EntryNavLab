extern int target_symbol(void);

void _start(void) {
    register long r0 __asm__("r0") = target_symbol();
    register long r7 __asm__("r7") = 1;
    __asm__ volatile("svc #0" : : "r"(r0), "r"(r7) : "memory");
    __builtin_unreachable();
}
