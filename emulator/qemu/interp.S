/* Lab-only ARM interpreter for a relocation-free probe. No library loading.
 * Linux initial stack: argc, argv[], NULL, envp[], NULL, auxiliary pairs.
 */
.syntax unified
.arm
.global _start
_start:
    ldr r0, [sp]
    add r1, sp, #8
    add r1, r1, r0, lsl #2
1:  ldr r2, [r1], #4
    cmp r2, #0
    bne 1b
2:  ldmia r1!, {r2, r3}
    cmp r2, #9              /* AT_ENTRY */
    beq 3f
    cmp r2, #0
    bne 2b
    mov r0, #90
    mov r7, #1
    svc #0
3:  mov r0, #HANDSHAKE            /* Handshake checked by the probe. */
    bx r3
