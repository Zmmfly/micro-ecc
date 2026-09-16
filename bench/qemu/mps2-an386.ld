/* Bare-metal linker script: QEMU `-M mps2-an386` (AN386 FPGA image, Cortex-M4).
 *
 * Note on memory naming: the AN386 image executes from ZBT SSRAM1, not from a
 * flash device. The ROM region below is the loaded/ROM footprint of the
 * firmware image, not non-volatile storage.
 *
 * Layout (identical to microbit.ld so results are directly comparable):
 *   0x00000000 .. 0x003FFFFF  (4 MiB SSRAM1)  vectors + text + rodata + .data LMA
 *   0x20000000 .. 0x20001FFF  (8 KiB SSRAM23) .data + .bss
 *   0x20002000 .. 0x20003FFF  (8 KiB)         stack, guard word at its floor
 */

ENTRY(Reset_Handler)

MEMORY
{
    ROM (rx)  : ORIGIN = 0x00000000, LENGTH = 4M
    RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 8K
}

__bench_board_id = 1;
__bench_tick_hz  = 25000000;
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

    ASSERT(. <= __stack_limit, "bench: globals overflow the 8K RAM window into the stack")

    /DISCARD/ :
    {
        *(.comment)
        *(.note*)
        *(.eh_frame*)
        *(.ARM.attributes)
    }
}
