// Page reader for the game instructions in the trainer menu (KickAssembler).
// Same controls in every crack: SPACE, CRSR, joystick right/down = next page,
// SHIFT+CRSR, joystick left/up = previous page (both wrap around); RETURN, D,
// RUN/STOP, left arrow or fire = back to the menu.
// Call guide_show between two runs of the TrainerMenuKit menu, then TM_RESUME.
// No KERNAL, no IRQ. $01, VIC, CIA and zero page are restored; the display is
// left as it was on entry (the kit leaves it blanked).
//
// Needs: GUIDE_SCREEN, GUIDE_COLOR_TEXT/_HEAD/_TITLE/_LINE, GUIDE_PACKED,
// GUIDE_PAGES, guide_page_lo/hi and, if packed, guide_left/guide_right
// (all but the first five come from tools: guide_text.py).
//
// Text stream: $00-$40 screen codes, up to $fa pair tokens (packed text),
// $fb/$fc/$fd line, title or heading colour for this row, $fe end of page, $ff next row.

.const G_NONE = 0
.const G_NEXT = 1
.const G_PREV = 2
.const G_EXIT = 3
.const G_OTHER = 4
.label G_SRC = $fb
.const G_BANK = GUIDE_SCREEN >> 14
.const G_REGS = List().add($d011,$d015,$d016,$d018,$d020,$d021,$dc02,$dc03,$dd00,$dd02)

guide_show:
    php
    sei
    cld
    lda $01
    pha
    lda #$35                    // text may lie under the BASIC ROM
    sta $01
    lda G_SRC
    pha
    lda G_SRC+1
    pha
.for (var i = 0; i < G_REGS.size(); i++) {
    lda G_REGS.get(i)
    pha
}
    lda #$0b                    // display off until the first page is complete
    sta $d011
    lda #0
    sta $d015
    sta $d020
    sta $d021
    sta $dc03
    sta guide_page
    lda #$ff
    sta $dc02
    lda $dd02
    ora #3
    sta $dd02
    lda $dd00
    and #$fc
    ora #3-G_BANK
    sta $dd00
    lda #((GUIDE_SCREEN & $3fff) >> 6) | $04    // ROM charset, upper case
    sta $d018
    lda #$08
    sta $d016
guide_draw:
    jsr guide_render
    jsr guide_frame
    lda #$1b
    sta $d011
guide_release:                  // two frames without any input
    ldx #2
!:  jsr guide_frame
    jsr guide_input
    cmp #G_NONE
    bne guide_release
    dex
    bne !-
guide_wait:
    jsr guide_frame
    jsr guide_input
    ldx guide_page
    cmp #G_NEXT
    bne !+
    inx
    cpx #GUIDE_PAGES            // forward on the last page: first page
    bne guide_turn
    ldx #0
    beq guide_turn
!:  cmp #G_PREV
    bne !+
    dex
    bpl guide_turn
    ldx #GUIDE_PAGES-1          // back on the first page: last page
guide_turn:
    stx guide_page
    jmp guide_draw
!:  cmp #G_EXIT
    bne guide_wait
guide_leave:
.for (var i = G_REGS.size()-1; i >= 0; i--) {
    pla
    sta G_REGS.get(i)
}
    pla
    sta G_SRC+1
    pla
    sta G_SRC
    pla
    sta $01
    plp
    rts

guide_frame:                    // next lower border
!:  lda $d012
    cmp #$fb
    beq !-
!:  lda $d012
    cmp #$fb
    bne !-
    rts

// ---- input: A = G_NONE, G_NEXT, G_PREV, G_EXIT or G_OTHER; keeps X ------
guide_input:
    lda #$ff
    sta $dc00
    lda $dc00                   // port 2
    and $dc01                   // port 1
    and #$1f
    cmp #$1f
    beq guide_keys
    lsr                         // up
    bcc guide_prev
    lsr                         // down
    bcc guide_next
    lsr                         // left
    bcc guide_prev
    lsr                         // right
    bcc guide_next
    lda #G_EXIT                 // fire: back to the menu
    rts
guide_next:
    lda #G_NEXT
    rts
guide_prev:
    lda #G_PREV
    rts
guide_keys:
    ldy #guide_key_col-guide_key_row-1
!:  lda guide_key_row,y
    sta $dc00
    lda $dc01
    and guide_key_col,y
    beq guide_hit
    dey
    bpl !-
    iny                         // Y = 0: all rows
    sty $dc00
    lda $dc01
    cmp #$ff
    beq !+
    lda #G_OTHER
    rts
!:  lda #G_NONE
    rts
guide_hit:
    lda guide_key_action,y
    cpy #2                      // cursor keys: SHIFT turns back
    bcs !+
    ldy #$fd
    sty $dc00
    bit $dc01                   // left SHIFT = column 7
    bpl guide_prev
    ldy #$bf
    sty $dc00
    ldy #0
    pha
    lda $dc01
    and #$10                    // right SHIFT
    beq guide_shifted
    pla
!:  rts
guide_shifted:
    pla
    jmp guide_prev

//                     CRSR>  CRSRv SPACE RETURN D    STOP  <-
guide_key_row:    .byte $fe,  $fe,  $7f,  $fe,  $fb,  $7f,  $7f
guide_key_col:    .byte $04,  $80,  $10,  $02,  $04,  $80,  $02
guide_key_action: .byte G_NEXT, G_NEXT, G_NEXT, G_EXIT, G_EXIT, G_EXIT, G_EXIT

// ---- draw one page: every cell is written once, nothing is cleared first ---
guide_render:
    ldx guide_page
    lda guide_page_lo,x
    sta G_SRC
    lda guide_page_hi,x
    sta G_SRC+1
    lda #<GUIDE_SCREEN
    sta guide_scr+1
    sta guide_col+1
    lda #>GUIDE_SCREEN
    sta guide_scr+2
    lda #$d8
    sta guide_col+2
    lda #25
    sta guide_rows
guide_row:
    lda #GUIDE_COLOR_TEXT
    sta guide_color+1
    ldy #0
    lda #$20                    // left margin
    jsr guide_put
guide_next_code:
    sty guide_column
    ldy #0
    lda (G_SRC),y
    ldy guide_column
    cmp #$fe
    beq guide_fill              // end of page: do not advance, the other rows stay empty
    inc G_SRC
    bne !+
    inc G_SRC+1
!:  cmp #$ff
    beq guide_fill
    cmp #$fb
    bcs guide_set_color
    jsr guide_emit
    jmp guide_next_code
guide_set_color:
    tax
    lda guide_colors-$fb,x
    sta guide_color+1
    bne guide_next_code
guide_fill:
!:  cpy #40
    beq !+
    lda #$20
    jsr guide_put
    jmp !-
!:  clc
    lda guide_scr+1
    adc #40
    sta guide_scr+1
    sta guide_col+1
    bcc !+
    inc guide_scr+2
    inc guide_col+2
!:  dec guide_rows
    bne guide_row
    rts

guide_emit:
.if (GUIDE_PACKED != 0) {
    cmp #$41
    bcc guide_put
    tax                         // pair token: left part, then right part
    lda guide_right-$41,x
    pha
    lda guide_left-$41,x
    jsr guide_emit
    pla
    jmp guide_emit
}
guide_put:
guide_scr:
    sta $ffff,y
guide_color:
    lda #0
guide_col:
    sta $ffff,y
    iny
    rts

guide_colors: .byte GUIDE_COLOR_LINE, GUIDE_COLOR_TITLE, GUIDE_COLOR_HEAD
guide_page:   .byte 0
guide_rows:   .byte 0
guide_column: .byte 0
guide_reader_end:
