/* Synthetic Linux exit(42), no interpreter or libc. */
.global _start
_start:
#ifdef __aarch64__
 mov x0, #42
 mov x8, #93
#else
 mov r0, #42
 mov r7, #1
#endif
 svc #0
