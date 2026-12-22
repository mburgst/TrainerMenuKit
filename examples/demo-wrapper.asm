; Demo/test caller: actions (A<>0) bump $02f1 and resume the menu.
.include "trainer-menu.inc"
* = $0801
        .word +, 10
        .byte $9e
        .text "2061"
        .byte 0
+       .word 0
start   jsr TM_COLD
again   sta $02f0
        beq demo_done
        inc $02f1
        jsr TM_RESUME
        jmp again
demo_done jmp demo_done
* = TM_BASE
        .binary "trainer-menu.bin"
