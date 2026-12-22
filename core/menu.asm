// TrainerMenuKit core (KickAssembler).
// Flicker-free trainer menu: the screen is built once while the display is
// blanked; afterwards only changed cells are written, in the lower border.
// No KERNAL calls, no IRQs (runs with I set), keyboard and joysticks are
// read straight from CIA1. Per-game data comes from the generated data.asm.
//
// ABI
//   BASE+0  jmp tm_cold    defaults -> values, cursor to first item, run menu
//   BASE+3  jmp tm_resume  keep values and cursor, run menu
//   BASE+6  tm_result      return code of the item that ended the menu
//   BASE+7  tm_values      one byte per item (NUM_ITEMS bytes)
// Returns A = tm_result. Caller's $01, VIC, CIA1 DDR and zero page are
// restored; the display stays blanked when EXIT_BLANK is set.

.const T_STATIC = 0
.const T_TOGGLE = 1
.const T_MASTER = 2
.const T_NUMBER = 3
.const T_CHOICE = 4
.const T_ACTION = 5
.const T_START = 6

.const B_UP = $01
.const B_DOWN = $02
.const B_LEFT = $04
.const B_RIGHT = $08
.const B_FIRE = $10
.const B_RETURN = $20
.const DIRMASK = B_UP|B_DOWN|B_LEFT|B_RIGHT

.const REP_DELAY = 18
.const REP_RATE = 4
.const FLASH_FRAMES = 6
.const DRAW_LIMIT = 36 // last raster line at which another row may start

.const ZS = ZP // screen pointer
.const ZC = ZP+2 // colour RAM pointer
.const ZT = ZP+4 // source pointer
.const COLOFF = (($d800 - SCREEN) >> 8) & $ff

tm_entry_cold: jmp tm_cold
tm_entry_resume: jmp tm_resume
tm_result: .byte 0
tm_values: .fill NUM_ITEMS, 0

.const SAVEREGS = List().add($d011,$d016,$d018,$d015,$d01b,$d01c,$d010,$d017,$d01d,$d020,$d021,$d025,$d026,$d027,$d028,$d029,$d02a,$d02b,$d02c,$d02d,$dc00,$dc02,$dc03,$dd02,$dd00)

tm_cold:
        ldx #NUM_ITEMS-1
!b: lda it_def,x
        sta tm_values,x
        dex
        bpl !b-
        lda #FIRST_SEL
        sta sel
tm_resume:
        php
        sei
        cld
        ldx #5
!b: lda ZP,x
        sta zpsave,x
        dex
        bpl !b-
        lda $01
        sta sv01
        lda #$35
        sta $01
        ldx #SAVEREGS.size()-1
!b: lda reg_lo,x
        sta tm_resume_rd+1
        lda reg_hi,x
        sta tm_resume_rd+2
tm_resume_rd: lda $ffff
        sta regsave,x
        dex
        bpl !b-
        jsr wait_frame
        lda #$0b
        sta $d011
        lda #0
        sta $d015
        sta $dc03
        sta exit_flag
        sta flash_t
        lda $dd02
        ora #3
        sta $dd02
        lda $dd00
        and #$fc
        ora #VICBANK_BITS
        sta $dd00
        lda #D018_VAL
        sta $d018
        lda #$08
        sta $d016
        lda #COL_BORDER
        sta $d020
        lda #COL_BG
        sta $d021
.if (CHARSET_COPY != 0) {
        jsr copy_charset
}
        jsr build_screen
.if (CURSOR_SPRITES != 0) {
        jsr init_sprites
}
        jsr read_input  // anything held on entry is ignored
        lda cur_s
        sta prev_s
        lda cur_k
        sta prev_k
        lda #0
        sta rep_cnt
        jsr wait_frame
        lda #$1b
        sta $d011
tm_frame:
        jsr wait_frame
        jsr draw_dirty
.if (CURSOR_SPRITES != 0) {
        jsr update_bar
}
.if (TITLE_SHIMMER != 0) {
        jsr shimmer
}
        jsr flash_tick
        jsr read_input
        jsr handle_input
        lda exit_flag
        beq tm_frame

// ---- exit -------------------------------------------------------------
tm_exit:
!b: jsr wait_frame  // wait until every control is released
        jsr read_input
        lda cur_s
        bne !b-
        lda cur_k
        cmp #$ff
        bne !b-
        jsr wait_frame
        lda #$0b
        sta $d011
        lda #0
        sta $d015
        ldx #SAVEREGS.size()-1
!b: lda reg_lo,x
        sta tm_exit_wr+1
        lda reg_hi,x
        sta tm_exit_wr+2
        lda regsave,x
tm_exit_wr: sta $ffff
        dex
        bne !b-
        lda regsave
.if (EXIT_BLANK != 0) {
        and #$ef
}
        sta $d011
        jsr apply_results
        ldx #5
!b: lda zpsave,x
        sta ZP,x
        dex
        bpl !b-
        lda sv01
        sta $01
        plp
        lda tm_result
        rts

// ---- frame sync: returns in the lower border (raster 251) ---------------
wait_frame:
!b: lda $d011
        bpl !b-
!b: lda $d011
        bmi !b-
!b: lda $d012
        cmp #$fb
        bcc !b-
        rts

// ---- screen setup -------------------------------------------------------
copy_charset:          // labels stay outside .if blocks (KickAssembler scopes them)
.if (CHARSET_COPY != 0) {
        lda #$33
        sta $01
        ldx #0
!b: lda $d000,x
        sta CHARSET_ADDR,x
        lda $d100,x
        sta CHARSET_ADDR+$100,x
        lda $d200,x
        sta CHARSET_ADDR+$200,x
        lda $d300,x
        sta CHARSET_ADDR+$300,x
        inx
        bne !b-
        lda #$35
        sta $01
        rts
}

build_screen:
        ldx #0
!b: lda #$20
        sta SCREEN,x
        sta SCREEN+$100,x
        sta SCREEN+$200,x
        sta SCREEN+$2e8,x
        lda #COL_BG
        sta $d800,x
        sta $d900,x
        sta $da00,x
        sta $dae8,x
        inx
        bne !b-
        jsr draw_runs
        ldx #NUM_ITEMS-1
        lda #1
!b: sta it_dirty,x
        dex
        bpl !b-
        sta help_dirty
        jsr draw_dirty
.if (CURSOR_SPRITES != 0) {
        jsr bar_target
        sta bar_y
}
        rts

// runs: row, col, colour, screen codes..., $ff ; list ends with row $ff
draw_runs:
        lda #<runs
        sta ZT
        lda #>runs
        sta ZT+1
draw_runs_run: ldy #0
        lda (ZT),y
        cmp #$ff
        beq draw_runs_done
        sta tmp
        iny
        lda (ZT),y
        ldy tmp
        jsr rowptr
        ldy #2
        lda (ZT),y
        sta tmpcol
        lda ZT
        clc
        adc #3
        sta ZT
        bcc !f+
        inc ZT+1
!f: ldy #0
        lda (ZT),y
        cmp #$fe  // $fe,char,count = repeated character
        bne draw_runs_str
        iny
        lda (ZT),y
        sta tmp
        iny
        lda (ZT),y
        tax
        ldy #0
!b: lda tmp
        sta (ZS),y
        lda tmpcol
        sta (ZC),y
        iny
        dex
        bne !b-
        ldy #3
        bne draw_runs_adv
draw_runs_str:
!b: lda (ZT),y
        cmp #$ff
        beq !f+
        sta (ZS),y
        lda tmpcol
        sta (ZC),y
        iny
        bne !b-
!f: iny
draw_runs_adv: tya
        clc
        adc ZT
        sta ZT
        bcc draw_runs_run
        inc ZT+1
        bne draw_runs_run
draw_runs_done: rts

// Y = row, A = column -> ZS screen, ZC colour RAM. Keeps X.
rowptr: clc
        adc scr_lo,y
        sta ZS
        sta ZC
        lda scr_hi,y
        adc #0
        sta ZS+1
        clc
        adc #COLOFF
        sta ZC+1
        rts

// ---- incremental drawing ------------------------------------------------
// Draws dirty items until the border time is used up; the rest follows in
// the next frame (NTSC has about 60 border lines, PAL about 110).
draw_dirty:
        ldx #NUM_ITEMS-1
!b: lda it_dirty,x
        beq !f+
        jsr in_time
        bcs draw_dirty_late
        lda #0
        sta it_dirty,x
        stx cur
        jsr draw_item
        ldx cur
!f: dex
        bpl !b-
        lda help_dirty
        beq draw_dirty_late
        jsr in_time
        bcs draw_dirty_late
        lda #0
        sta help_dirty
        jsr draw_help
draw_dirty_late: rts

// C clear while there is still time for one row before raster line 51
in_time: lda $d011
        bmi !f+
        lda $d012
        cmp #DRAW_LIMIT
        bcc !f+
        cmp #$fb
        bcs !f+
        sec  // DRAW_LIMIT..250: too late for this frame
        rts
!f: clc
        rts

// X = item
draw_item:
        lda it_type,x
        bne !f+
        rts
!f: jsr is_disabled
        beq !f+
        lda #COL_DIS
        bne draw_item_lab
!f: lda #COL_LABEL
        cpx sel
        bne draw_item_lab
        lda #COL_SEL
draw_item_lab: sta tmpcol
        ldy it_row,x
        lda #LABCOL
        jsr rowptr
        ldy it_len,x
        dey
        lda tmpcol
!b: sta (ZC),y
        dey
        bpl !b-
        lda it_type,x
        cmp #T_ACTION
        bcc !f+
        rts
!f: lda tmpcol  // value colour
        cmp #COL_DIS
        beq draw_item_vcol
        cpx flash_item
        bne !f+
        lda flash_t
        beq !f+
        lda #COL_FLASH
        bne draw_item_vcol
!f: lda it_type,x
        cmp #T_NUMBER
        bcs draw_item_von
        lda tm_values,x
        bne draw_item_von
        lda #COL_VOFF
        bne draw_item_vcol
draw_item_von: lda #COL_VON
draw_item_vcol: sta tmpcol
        ldy it_row,x
        lda #VALCOL
        jsr rowptr
        ldy #VALW-1
        lda tmpcol
!b: sta (ZC),y
        dey
        bpl !b-
        lda it_type,x
        cmp #T_NUMBER
        beq draw_item_num
        lda it_vbase,x
        clc
        adc tm_values,x
        tay
        lda str_lo,y
        sta ZT
        lda str_hi,y
        sta ZT+1
        ldy #VALW-1
!b: lda (ZT),y
        sta (ZS),y
        dey
        bpl !b-
        rts
draw_item_num: ldy #VALW-1
        lda #$20
!b: sta (ZS),y
        dey
        bpl !b-
        lda tm_values,x
        jsr num_digits
        ldy #VALW-1
        ldx #2
!b: lda digbuf,x
        sta (ZS),y
        dey
        dex
        bpl !b-
        rts

// A = 0..255 -> digbuf = 3 screen-code digits, leading zeros as spaces
num_digits:
        ldy #$2f
        sec
!b: iny
        sbc #100
        bcs !b-
        adc #100
        sty digbuf
        ldy #$2f
        sec
!b: iny
        sbc #10
        bcs !b-
        adc #10
        sty digbuf+1
        ora #$30
        sta digbuf+2
        lda digbuf
        cmp #$30
        bne !f+
        lda #$20
        sta digbuf
        lda digbuf+1
        cmp #$30
        bne !f+
        lda #$20
        sta digbuf+1
!f: rts

draw_help:
.if (HELP_ROW != $ff) {
        ldy #HELP_ROW
        lda #0
        jsr rowptr
        ldy #39
        lda #$20
!b: sta (ZS),y
        dey
        bpl !b-
        ldx sel
        lda help_hi,x
        beq !f+
        sta ZT+1
        lda help_lo,x
        sta ZT
        ldy #0
        lda (ZT),y  // first byte: start column (>= 1)
        sec
        sbc #1
        ldy #HELP_ROW
        jsr rowptr
        ldy #1
!b: lda (ZT),y
        cmp #$ff
        beq !f+
        sta (ZS),y
        lda #COL_HELP
        sta (ZC),y
        iny
        bne !b-
!f:
}
        rts


flash_tick:
        lda flash_t
        beq !f+
        dec flash_t
        bne !f+
        ldx flash_item
        lda #1
        sta it_dirty,x
!f: rts

// ---- item state ---------------------------------------------------------
// X = item -> A/Z: nonzero when greyed out by the master switch. Keeps X, Y.
is_disabled:
.if (MASTER_IDX != $ff) {
        lda it_gated,x  // 1 = gated by the master switch
        cmp #1
        bne !f+
        lda tm_values+MASTER_IDX
        eor #1
        rts
!f:
}
        lda #0
        rts

// X = item -> A/Z: nonzero when the cursor may rest on it. Keeps X, Y.
selectable:
        lda it_type,x
        beq !f+
        lda it_gated,x  // 2 = read-only value (shown, never selected)
        cmp #2
        beq selectable_ro
        jsr is_disabled
        eor #1
!f: rts
selectable_ro: lda #0
        rts

// ---- input --------------------------------------------------------------
// cur_s = direction/fire/return bits, cur_k = matrix code (row*8+col) or $ff
read_input:
        lda #$ff  // port A drives all rows high: no key reaches
        sta $dc02  // $dc01, so it shows joystick 1 only
        sta $dc00
        sta cur_k
        lda $dc00  // joystick 2 pulls port A pins low
        and $dc01
        eor #$ff
        and #$1f
        sta cur_s
        lda #0
        sta shift
        lda cur_s  // a held joystick ghosts the matrix
        bne read_input_keys_done
        ldy #0
read_input_row: lda rowsel,y
        sta $dc00
        lda $dc01
        eor #$ff
        beq read_input_next
        sta tmp
        tya
        asl
        asl
        asl
        sta code
        ldx #8
!b: lsr tmp
        bcc read_input_nob
        lda code
        cmp #$0f
        beq read_input_sh
        cmp #$34
        beq read_input_sh
        sta cur_k
        jmp read_input_nob
read_input_sh: lda #1
        sta shift
read_input_nob: inc code
        dex
        bne !b-
read_input_next: iny
        cpy #8
        bne read_input_row
        lda #$ff
        sta $dc00
read_input_keys_done:
.if (TEST_HOOKS != 0) {
        lda tm_inject_key
        cmp #$ff
        beq !f+
        sta cur_k
!f:
}
        lda cur_k  // translate navigation keys
        cmp #$07  // CRSR down / up
        bne !f+
        lda #B_DOWN
        ldx shift
        beq read_input_nav
        lda #B_UP
        bne read_input_nav
!f: cmp #$02  // CRSR right / left
        bne !f+
        lda #B_RIGHT
        ldx shift
        beq read_input_nav
        lda #B_LEFT
        bne read_input_nav
!f: cmp #$3c  // space
        bne !f+
        lda #B_FIRE
        bne read_input_nav
!f: cmp #$01  // return
        bne !f+
        lda #B_RETURN
read_input_nav: ora cur_s
        sta cur_s
        lda #$ff
        sta cur_k
!f: rts

rowsel: .byte $fe,$fd,$fb,$f7,$ef,$df,$bf,$7f
reg_lo: .fill SAVEREGS.size(), <SAVEREGS.get(i)
reg_hi: .fill SAVEREGS.size(), >SAVEREGS.get(i)

handle_input:
        lda prev_s
        eor #$ff
        and cur_s
        sta new_s
        lda cur_s
        cmp prev_s
        bne handle_input_rr
        and #DIRMASK
        beq handle_input_rr
        inc rep_cnt
        lda rep_cnt
        cmp #REP_DELAY
        bcc handle_input_rd
        lda #REP_DELAY-REP_RATE
        sta rep_cnt
        lda cur_s
        and #DIRMASK
        ora new_s
        sta new_s
        jmp handle_input_rd
handle_input_rr: lda #0
        sta rep_cnt
handle_input_rd: lda cur_s
        sta prev_s
        lda cur_k  // hotkey on a fresh press
        cmp prev_k
        sta prev_k
        beq handle_input_nohot
        cmp #$ff
        beq handle_input_nohot
        ldx #NUM_ITEMS-1
!b: cmp it_key,x
        beq !f+
        dex
        bpl !b-
        bmi handle_input_nohot
!f: jsr selectable
        beq handle_input_nohot
        jsr set_sel
        jmp activate
handle_input_nohot: lda new_s
        and #B_RETURN
        beq !f+
.if (START_IDX != $ff) {
        ldx #START_IDX
        jmp do_exit
}
!f: lda new_s
        and #B_FIRE
        beq !f+
        ldx sel
        jmp activate
!f: lda new_s
        and #B_UP
        beq !f+
        lda #$ff
        jmp move_sel
!f: lda new_s
        and #B_DOWN
        beq !f+
        lda #1
        jmp move_sel
!f: lda new_s
        and #B_LEFT
        beq !f+
        lda #$ff
        jmp change
!f: lda new_s
        and #B_RIGHT
        beq !f+
        lda #1
        jmp change
!f: rts

// X = item: run an action or step a value forward
activate:
        lda it_type,x
        cmp #T_ACTION
        bcs do_exit
        lda #1
        jmp change
do_exit: lda it_ret,x
        sta tm_result
        lda #1
        sta exit_flag
        rts

// A = +1 / -1 : move the cursor to the next selectable item, wrapping
move_sel:
        sta tmpdir
        ldx sel
        ldy #NUM_ITEMS
move_sel_mv: txa
        clc
        adc tmpdir
        tax
        cpx #NUM_ITEMS
        bcc !f+
        ldx #0
        lda tmpdir
        bpl !f+
        ldx #NUM_ITEMS-1
!f: jsr selectable
        bne set_sel
        dey
        bne move_sel_mv
        rts

// X = new cursor item
set_sel: cpx sel
        beq !f+
        lda #1
        ldy sel
        sta it_dirty,y
        stx sel
        sta it_dirty,x
        sta help_dirty
!f: rts

// A = +1 / -1 : change the value under the cursor
change: sta tmpdir
        ldx sel
        lda it_type,x
        cmp #T_ACTION
        bcs change_cdone
        cmp #T_NUMBER
        bcs change_numch
        lda tm_values,x
        eor #1
        jmp change_cst
change_numch: lda tmpdir
        bmi change_dec
        lda tm_values,x
        cmp it_max,x
        bcc !f+
        lda it_min,x
        jmp change_cst
!f: adc #1
        jmp change_cst
change_dec: lda tm_values,x
        cmp it_min,x
        beq !f+
        bcc !f+
        sbc #1
        jmp change_cst
!f: lda it_max,x
change_cst: sta tm_values,x
        lda #1
        sta it_dirty,x
        stx flash_item
        lda #FLASH_FRAMES
        sta flash_t
.if (MASTER_IDX != $ff) {
        cpx #MASTER_IDX
        bne change_cdone
        ldy #NUM_ITEMS-1
        lda #1
!b: sta it_dirty,y
        dey
        bpl !b-
}
change_cdone: rts

// ---- cursor bar (7 x-expanded multicolour sprites behind the text) -------
bar_target:
.if (CURSOR_SPRITES != 0) {
        ldx sel
        lda it_row,x
        asl
        asl
        asl
        clc
        adc #BAR_Y0
        rts
}
update_bar:
.if (CURSOR_SPRITES != 0) {
        jsr bar_target
        sta tmp
        lda bar_y
        cmp tmp
        beq update_bar_set
        bcc update_bar_down
        sbc tmp
        lsr
        adc #0
        sta tmpdir
        lda bar_y
        sec
        sbc tmpdir
        sta bar_y
        jmp update_bar_set
update_bar_down: lda tmp
        sec
        sbc bar_y
        lsr
        adc #0
        clc
        adc bar_y
        sta bar_y
update_bar_set: lda bar_y
        sta $d001
        sta $d003
        sta $d005
        sta $d007
        sta $d009
        sta $d00b
        sta $d00d
        rts
}
init_sprites:
.if (CURSOR_SPRITES != 0) {
        ldx #63
!b: lda bar_shape,x
        sta SPRITE_ADDR,x
        dex
        bpl !b-
        ldx #6
!b: lda #SPRITE_PTR
        sta SCREEN+$3f8,x
        lda #BAR_C2
        sta $d027,x
        lda bar_x,x
        pha
        txa
        asl
        tay
        pla
        sta $d000,y
        dex
        bpl !b-
        lda #BAR_C1
        sta $d025
        lda #BAR_C3
        sta $d026
        lda #BAR_MSB
        sta $d010
        lda #$7f
        sta $d01c
        sta $d01d
        sta $d01b
        lda #0
        sta $d017
        jsr update_bar
        lda #$7f
        sta $d015
        rts
}

shimmer:
.if (TITLE_SHIMMER != 0) {
        dec sh_cnt
        bpl !f+
        lda #2
        sta sh_cnt
        inc sh_phase
        ldx #39
!b: txa
        clc
        adc sh_phase
        and #15
        tay
        lda sh_tab,y
        sta $d800+TITLE_ROW*40,x
        dex
        bpl !b-
!f: rts
}

// ---- variables ----------------------------------------------------------
sel: .byte FIRST_SEL
tm_inject_key:
.if (TEST_HOOKS != 0) {
        .byte $ff
}
it_dirty: .fill NUM_ITEMS, 0
zpsave: .fill 6, 0
regsave: .fill SAVEREGS.size(), 0
sv01: .byte 0
cur_s: .byte 0
prev_s: .byte 0
new_s: .byte 0
cur_k: .byte 0
prev_k: .byte 0
shift: .byte 0
code: .byte 0
rep_cnt: .byte 0
tmp: .byte 0
tmpdir: .byte 0
tmpcol: .byte 0
cur: .byte 0
flash_item: .byte $ff
flash_t: .byte 0
help_dirty: .byte 0
exit_flag: .byte 0
digbuf: .fill 3, 0
bar_y: .byte 0
sh_cnt: .byte 0
sh_phase: .byte 0
