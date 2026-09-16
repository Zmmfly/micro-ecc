/* Bare-metal linker script: QEMU `-M microbit` (nRF51822-class, Cortex-M0).
 *
 * Layout (all sizes fixed so both boards are directly comparable):
 *   ROM  0x00000000 .. 0x0003FFFF  (256 KiB)  vectors + text + rodata + .data LMA
 *   RAM  0x20000000 .. 0x20001FFF  (  8 KiB)  .data + .bss + heap-free globals
 *        0x20002000 .. 0x20003FFF  (  8 KiB)  stack, guard word at its floor
 *
 * The 8 KiB global window is a hard memory-region limit: a firmware that does
 * not fit fails to link instead of silently overlapping the stack.
 */

ENTRY(Reset_Handler)

MEMORY
{
    ROM (rx)  : ORIGIN = 0x00000000, LENGTH = 256K
    RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 8K
}

/* Absolute symbols read by the firmware (never garbage-collected). */
__bench_board_id = 0;
__bench_tick_hz  = 16000000;
__stack_limit    = ORIGIN(RAM) + LENGTH(RAM);
__stack_size     = 8K;
_estack          = __stack_limit + __stack_size;

SECTIONS
{
    .isr_vector : ALIGN(4)
    {
        KEEP(*(.isr_vector))
    } > ROM

    .text : ALIGN(4)
    {
        *(.text .text.*)
        *(.rodata .rodata.*)
        *(.glue_7 .glue_7t)
        . = ALIGN(4);
        _etext = .;
    } > ROM

    .ARM.exidx : ALIGN(4)
    {
        __exidx_start = .;
        *(.ARM.exidx*)
        __exidx_end = .;
    } > ROM

    .data : ALIGN(4)
    {
        _sdata = .;
        *(.data .data.*)
        . = ALIGN(4);
        _edata = .;
    } > RAM AT > ROM
    _sidata = LOADADDR(.data);

    .bss (NOLOAD) : ALIGN(4)
    {
        _sbss = .;
        *(.bss .bss.*)
        *(COMMON)
        . = ALIGN(4);
        _ebss = .;
    } > RAM

    /* Fail loudly rather than let data/bss silently reach the stack. */
    ASSERT(. <= __stack_limit, "bench: globals overflow the 8K RAM window into the stack")

    /DISCARD/ :
    {
        *(.comment)
        *(.note*)
        *(.eh_frame*)
        *(.ARM.attributes)
    }
}
