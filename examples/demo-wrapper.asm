// Demo/test caller (KickAssembler): actions (A<>0) bump $02f1 and resume the menu.
#import "trainer-menu-symbols.asm"
BasicUpstart2(start)
start:  jsr TM_COLD
again:  sta $02f0
        beq demo_done
        inc $02f1
        jsr TM_RESUME
        jmp again
demo_done:
        jmp demo_done
* = TM_BASE "menu"
        .import binary "trainer-menu.bin"
