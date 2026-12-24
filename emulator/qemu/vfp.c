__attribute__((noinline)) float scale(float value) { return value * 2.0f; }

void _start(void) {
    volatile float input = 21.0f;
    register int status __asm__("r0") = (int)scale(input);
    register int syscall __asm__("r7") = 1;
    __asm__ volatile("svc #0" : : "r"(status), "r"(syscall) : "memory");
    __builtin_unreachable();
}
