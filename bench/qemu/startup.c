/* Reset handling, vector table and freestanding support for the bare-metal
 * QEMU benchmark firmware.
 *
 * The vector table MUST live at address 0: an M-profile core takes the initial
 * SP from word 0 and the reset PC from word 1; the ELF entry address is not
 * used by QEMU when it loads a -kernel image this way. Bit 0 of every handler
 * address is therefore 1 (Thumb state).
 */

#include <stdint.h>

extern uint32_t _sidata, _sdata, _edata, _sbss, _ebss, _estack;
extern uint32_t __stack_limit;

void Reset_Handler(void);
void HardFault_Handler(void);
void Default_Handler(void);
void bench_main(void);

__attribute__((section(".isr_vector"), used))
const void *const g_vectors[16 + 32] = {
    (const void *)&_estack,
    (const void *)Reset_Handler,
    (const void *)Default_Handler, /* NMI: unused */
    (const void *)HardFault_Handler,
    0, 0, 0, 0, 0, 0, 0,      /* reserved */
    0,                        /* SVC: none used */
    0, 0,                     /* reserved */
    (const void *)Default_Handler, /* PendSV */
    (const void *)Default_Handler, /* SysTick (interrupt disabled, polling only) */
    /* 32 external IRQs, all unused in this firmware */
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
};

void Default_Handler(void)
{
    for (;;) {
    }
}

void Reset_Handler(void)
{
    uint32_t *src = &_sidata;
    uint32_t *dst = &_sdata;

    while (dst < &_edata) {
        *dst++ = *src++;
    }
    dst = &_sbss;
    while (dst < &_ebss) {
        *dst++ = 0u;
    }

    bench_main();
    for (;;) {
    }
}

/* --- freestanding runtime support -------------------------------------- */
/* The firmware is linked -nostdlib, so the few routines the compiler may emit
   (or that the code calls) are provided here instead of pulling in newlib. */

void *memcpy(void *dst, const void *src, unsigned int n)
{
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    while (n--) {
        *d++ = *s++;
    }
    return dst;
}

void *memmove(void *dst, const void *src, unsigned int n)
{
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    if (d == s || n == 0u) {
        return dst;
    }
    if (d < s) {
        while (n--) {
            *d++ = *s++;
        }
    } else {
        d += n;
        s += n;
        while (n--) {
            *--d = *--s;
        }
    }
    return dst;
}

void *memset(void *dst, int c, unsigned int n)
{
    unsigned char *d = (unsigned char *)dst;
    while (n--) {
        *d++ = (unsigned char)c;
    }
    return dst;
}

int memcmp(const void *a, const void *b, unsigned int n)
{
    const unsigned char *x = (const unsigned char *)a;
    const unsigned char *y = (const unsigned char *)b;
    while (n--) {
        if (*x != *y) {
            return (int)*x - (int)*y;
        }
        ++x;
        ++y;
    }
    return 0;
}

/* ARM EABI helpers the compiler can emit for aggregate copies. */
void __aeabi_memcpy(void *dst, const void *src, unsigned int n)
{
    (void)memcpy(dst, src, n);
}

void __aeabi_memcpy4(void *dst, const void *src, unsigned int n)
{
    (void)memcpy(dst, src, n);
}

void __aeabi_memcpy8(void *dst, const void *src, unsigned int n)
{
    (void)memcpy(dst, src, n);
}

void __aeabi_memmove(void *dst, const void *src, unsigned int n)
{
    (void)memmove(dst, src, n);
}

void __aeabi_memmove4(void *dst, const void *src, unsigned int n)
{
    (void)memmove(dst, src, n);
}

void __aeabi_memset(void *dst, unsigned int n, int c)
{
    (void)memset(dst, c, n);
}

void __aeabi_memset4(void *dst, unsigned int n, int c)
{
    (void)memset(dst, c, n);
}

void __aeabi_memclr(void *dst, unsigned int n)
{
    (void)memset(dst, 0, n);
}

void __aeabi_memclr4(void *dst, unsigned int n)
{
    (void)memset(dst, 0, n);
}

void __aeabi_memclr8(void *dst, unsigned int n)
{
    (void)memset(dst, 0, n);
}

void __aeabi_unwind_cpp_pr0(void);
void __aeabi_unwind_cpp_pr1(void);
void __aeabi_unwind_cpp_pr2(void);

void __aeabi_unwind_cpp_pr0(void)
{
    for (;;) {
    }
}

void __aeabi_unwind_cpp_pr1(void)
{
    for (;;) {
    }
}

void __aeabi_unwind_cpp_pr2(void)
{
    for (;;) {
    }
}
