/* QEMU virt PL011, not a BMW address. */
.global _start
_start:
 ldr r0, =0x09000000
 mov r1, #79
 str r1, [r0]
 mov r1, #75
 str r1, [r0]
 mov r0, #0x18
 ldr r1, =0x20026
 svc #0x123456
