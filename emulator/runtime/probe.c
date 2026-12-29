extern int lab_answer(void);
extern void _exit(int) __attribute__((noreturn));

void _start(void) {
    _exit(lab_answer());
}
