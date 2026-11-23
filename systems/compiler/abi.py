"""Documented calling conventions for MutyX Systems native code."""

ABI = """MutyX Systems native ABI (i386, 32-bit protected mode)

Registers
  eax        first return value; scratch in expressions
  ecx, edx   scratch; always caller-saved
  ebx, esi, edi
             callee-saved. Generated tasks do not use them for values.
  esp        stack pointer, grows down, 4-byte aligned
  ebp        frame pointer

Call sequence (cdecl-like)
  1. The caller evaluates arguments left to right and pushes each one.
  2. The caller executes 'call target'.  The callee sees the return address at
     [ebp+4] and the last argument at [ebp+8].
  3. The callee runs 'push ebp; mov ebp, esp; sub esp, locals*4', copies each
     argument into its local slot, and returns its value in eax.
  4. The callee restores esp/ebp and returns.  The caller adds 4*argc to esp.

Stack frame
  [ebp+8+4*(n-1-i)]  argument i (last argument is nearest ebp+8)
  [ebp-4*(slot+1)]   local slot (parameters occupy slots 0..n-1)
  [ebp]              saved caller ebp
  [ebp+4]            return address

Environment
  * Multiboot v1 handoff: 32-bit protected mode, interrupts off, paging off.
  * The bootstrap sets esp to 0x00200000.
  * No stack protector, no red zone, no SSE alignment guarantees.
  * The compiled image never returns to the loader; it halts.
"""

ABI_64 = """MutyX Systems native ABI (x86_64, long mode)

Registers
  rax        first return value; scratch in expressions
  rcx, rdx, rsi, rdi
             scratch; always caller-saved
  rbx, rbp   callee-saved; generated tasks do not use them for values
  r8-r15     never used by generated code or the runtime
  rsp        stack pointer, grows down; no SSE alignment guarantee
  rbp        frame pointer

Values
  Every Number, Boolean, Pointer, frame slot and argument is 64-bit.  All
  value operations carry the REX.W prefix.  Number is signed 64-bit; division
  is 'cqo' followed by 'idiv r64'.

Call sequence (cdecl-like, 8-byte slots)
  1. The caller evaluates arguments left to right and pushes each one (8 bytes).
  2. The caller executes 'call target'.  The callee sees the return address at
     [rbp+8] and the last argument at [rbp+16].
  3. The callee runs 'push rbp; mov rbp, rsp; sub rsp, locals*8' and copies each
     argument from [rbp+16+8*(argc-1-i)] into its local slot.
  4. The callee returns its value in rax, restores rsp/rbp and returns.  The
     caller adds 8*argc to rsp.

Stack frame
  [rbp+16+8*(n-1-i)] argument i (last argument is nearest rbp+16)
  [rbp-8*(slot+1)]   local slot (parameters occupy slots 0..n-1)
  [rbp]              saved caller rbp
  [rbp+8]            return address

Environment
  * Multiboot v1 handoff in 32-bit protected mode, then the shared long-mode
    entry switches to 64-bit mode and loads the data segments.
  * The kernel object sets rsp to 0x0000000101000000 (the high window).
  * Heap and stack are mapped above 4 GiB; the image itself stays low.
  * No stack protector, no red zone.
  * The compiled image never returns to the loader; it halts.
"""
