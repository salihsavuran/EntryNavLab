.syntax unified
.arm
.fpu vfpv3-d16
.global _start
_start:
    cmp r0, #21
    bne 1f
    vmov s0, r0
    vcvt.f32.s32 s0, s0
    vadd.f32 s0, s0, s0
    vcvt.s32.f32 s0, s0
    vmov r0, s0
    b 2f
1:  mov r0, #91
2:  mov r7, #1
    svc #0
