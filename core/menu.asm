; TrainerMenuKit core (64tass).
; Flicker-free trainer menu: the screen is built once while the display is
; blanked; afterwards only changed cells are written, in the lower border.
; No KERNAL calls, no IRQs (runs with I set), keyboard and joysticks are
; read straight from CIA1. Per-game data comes from the generated data.asm.
;
; ABI
;   BASE+0  jmp tm_cold    defaults -> values, cursor to first item, run menu
;   BASE+3  jmp tm_resume  keep values and cursor, run menu
;   BASE+6  tm_result      return code of the item that ended the menu
;   BASE+7  tm_values      one byte per item (NUM_ITEMS bytes)
; Returns A = tm_result. Caller's $01, VIC, CIA1 DDR and zero page are
; restored; the display stays blanked when EXIT_BLANK is set.

T_STATIC = 0
T_TOGGLE = 1
T_MASTER = 2
T_NUMBER = 3
T_CHOICE = 4
T_ACTION = 5
T_START  = 6

B_UP     = $01
B_DOWN   = $02
B_LEFT   = $04
B_RIGHT  = $08
B_FIRE   = $10
B_RETURN = $20
DIRMASK  = B_UP|B_DOWN|B_LEFT|B_RIGHT

REP_DELAY = 18
REP_RATE  = 4
FLASH_FRAMES = 6
DRAW_LIMIT = 36           ; last raster line at which another row may start

ZS = ZP          ; screen pointer
ZC = ZP+2        ; colour RAM pointer
ZT = ZP+4        ; source pointer
COLOFF = (($d800 - SCREEN) >> 8) & $ff

tm_entry_cold   jmp tm_cold
tm_entry_resume jmp tm_resume
tm_result       .byte 0
tm_values       .fill NUM_ITEMS, 0

SAVEREGS = [$d011,$d016,$d018,$d015,$d01b,$d01c,$d010,$d017,$d01d,$d020,$d021,$d025,$d026,$d027,$d028,$d029,$d02a,$d02b,$d02c,$d02d,$dc00,$dc02,$dc03,$dd02,$dd00]

tm_cold
        ldx #NUM_ITEMS-1
-       lda it_def,x
        sta tm_values,x
        dex
        bpl -
        lda #FIRST_SEL
        sta sel
tm_resume
        php
        sei
        cld
        ldx #5
-       lda ZP,x
        sta zpsave,x
        dex
        bpl -
        lda $01
        sta sv01
        lda #$35
        sta $01
        ldx #len(SAVEREGS)-1
-       lda reg_lo,x
        sta _rd+1
        lda reg_hi,x
        sta _rd+2
_rd     lda $ffff
        sta regsave,x
        dex
        bpl -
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
.if CHARSET_COPY
        jsr copy_charset
.endif
        jsr build_screen
.if CURSOR_SPRITES
        jsr init_sprites
.endif
        jsr read_input          ; anything held on entry is ignored
        lda cur_s
        sta prev_s
        lda cur_k
        sta prev_k
        lda #0
        sta rep_cnt
        jsr wait_frame
        lda #$1b
        sta $d011
tm_frame
        jsr wait_frame
        jsr draw_dirty
.if CURSOR_SPRITES
        jsr update_bar
.endif
.if TITLE_SHIMMER
        jsr shimmer
.endif
        jsr flash_tick
        jsr read_input
        jsr handle_input
        lda exit_flag
        beq tm_frame

; ---- exit -------------------------------------------------------------
tm_exit
-       jsr wait_frame          ; wait until every control is released
        jsr read_input
        lda cur_s
        bne -
        lda cur_k
        cmp #$ff
        bne -
        jsr wait_frame
        lda #$0b
        sta $d011
        lda #0
        sta $d015
        ldx #len(SAVEREGS)-1
-       lda reg_lo,x
        sta _wr+1
        lda reg_hi,x
        sta _wr+2
        lda regsave,x
_wr     sta $ffff
        dex
        bne -
        lda regsave
.if EXIT_BLANK
        and #$ef
.endif
        sta $d011
        jsr apply_results
        ldx #5
-       lda zpsave,x
        sta ZP,x
        dex
        bpl -
        lda sv01
        sta $01
        plp
        lda tm_result
        rts

; ---- frame sync: returns in the lower border (raster 251) ---------------
wait_frame
-       lda $d011
        bpl -
-       lda $d011
        bmi -
-       lda $d012
        cmp #$fb
        bcc -
        rts

; ---- screen setup -------------------------------------------------------
.if CHARSET_COPY
copy_charset
        lda #$33
        sta $01
        ldx #0
-       lda $d000,x
        sta CHARSET_ADDR,x
        lda $d100,x
        sta CHARSET_ADDR+$100,x
        lda $d200,x
        sta CHARSET_ADDR+$200,x
        lda $d300,x
        sta CHARSET_ADDR+$300,x
        inx
        bne -
        lda #$35
        sta $01
        rts
.endif

build_screen
        ldx #0
-       lda #$20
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
        bne -
        jsr draw_runs
        ldx #NUM_ITEMS-1
        lda #1
-       sta it_dirty,x
        dex
        bpl -
        sta help_dirty
        jsr draw_dirty
.if CURSOR_SPRITES
        jsr bar_target
        sta bar_y
.endif
        rts

; runs: row, col, colour, screen codes..., $ff ; list ends with row $ff
draw_runs
        lda #<runs
        sta ZT
        lda #>runs
        sta ZT+1
_run    ldy #0
        lda (ZT),y
        cmp #$ff
        beq _done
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
        bcc +
        inc ZT+1
+       ldy #0
        lda (ZT),y
        cmp #$fe                ; $fe,char,count = repeated character
        bne _str
        iny
        lda (ZT),y
        sta tmp
        iny
        lda (ZT),y
        tax
        ldy #0
-       lda tmp
        sta (ZS),y
        lda tmpcol
        sta (ZC),y
        iny
        dex
        bne -
        ldy #3
        bne _adv
_str
-       lda (ZT),y
        cmp #$ff
        beq +
        sta (ZS),y
        lda tmpcol
        sta (ZC),y
        iny
        bne -
+       iny
_adv    tya
        clc
        adc ZT
        sta ZT
        bcc _run
        inc ZT+1
        bne _run
_done   rts

; Y = row, A = column -> ZS screen, ZC colour RAM. Keeps X.
rowptr  clc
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

; ---- incremental drawing ------------------------------------------------
; Draws dirty items until the border time is used up; the rest follows in
; the next frame (NTSC has about 60 border lines, PAL about 110).
draw_dirty
        ldx #NUM_ITEMS-1
-       lda it_dirty,x
        beq +
        jsr in_time
        bcs _late
        lda #0
        sta it_dirty,x
        stx cur
        jsr draw_item
        ldx cur
+       dex
        bpl -
        lda help_dirty
        beq _late
        jsr in_time
        bcs _late
        lda #0
        sta help_dirty
        jsr draw_help
_late   rts

; C clear while there is still time for one row before raster line 51
in_time lda $d011
        bmi +
        lda $d012
        cmp #DRAW_LIMIT
        bcc +
        cmp #$fb
        bcs +
        sec                     ; DRAW_LIMIT..250: too late for this frame
        rts
+       clc
        rts

; X = item
draw_item
        lda it_type,x
        bne +
        rts
+       jsr is_disabled
        beq +
        lda #COL_DIS
        bne _lab
+       lda #COL_LABEL
        cpx sel
        bne _lab
        lda #COL_SEL
_lab    sta tmpcol
        ldy it_row,x
        lda #LABCOL
        jsr rowptr
        ldy it_len,x
        dey
        lda tmpcol
-       sta (ZC),y
        dey
        bpl -
        lda it_type,x
        cmp #T_ACTION
        bcc +
        rts
+       lda tmpcol              ; value colour
        cmp #COL_DIS
        beq _vcol
        cpx flash_item
        bne +
        lda flash_t
        beq +
        lda #COL_FLASH
        bne _vcol
+       lda it_type,x
        cmp #T_NUMBER
        bcs _von
        lda tm_values,x
        bne _von
        lda #COL_VOFF
        bne _vcol
_von    lda #COL_VON
_vcol   sta tmpcol
        ldy it_row,x
        lda #VALCOL
        jsr rowptr
        ldy #VALW-1
        lda tmpcol
-       sta (ZC),y
        dey
        bpl -
        lda it_type,x
        cmp #T_NUMBER
        beq _num
        lda it_vbase,x
        clc
        adc tm_values,x
        tay
        lda str_lo,y
        sta ZT
        lda str_hi,y
        sta ZT+1
        ldy #VALW-1
-       lda (ZT),y
        sta (ZS),y
        dey
        bpl -
        rts
_num    ldy #VALW-1
        lda #$20
-       sta (ZS),y
        dey
        bpl -
        lda tm_values,x
        jsr num_digits
        ldy #VALW-1
        ldx #2
-       lda digbuf,x
        sta (ZS),y
        dey
        dex
        bpl -
        rts

; A = 0..255 -> digbuf = 3 screen-code digits, leading zeros as spaces
num_digits
        ldy #$2f
        sec
-       iny
        sbc #100
        bcs -
        adc #100
        sty digbuf
        ldy #$2f
        sec
-       iny
        sbc #10
        bcs -
        adc #10
        sty digbuf+1
        ora #$30
        sta digbuf+2
        lda digbuf
        cmp #$30
        bne +
        lda #$20
        sta digbuf
        lda digbuf+1
        cmp #$30
        bne +
        lda #$20
        sta digbuf+1
+       rts

draw_help
.if HELP_ROW != $ff
        ldy #HELP_ROW
        lda #0
        jsr rowptr
        ldy #39
        lda #$20
-       sta (ZS),y
        dey
        bpl -
        ldx sel
        lda help_hi,x
        beq +
        sta ZT+1
        lda help_lo,x
        sta ZT
        ldy #0
        lda (ZT),y              ; first byte: start column (>= 1)
        sec
        sbc #1
        ldy #HELP_ROW
        jsr rowptr
        ldy #1
-       lda (ZT),y
        cmp #$ff
        beq +
        sta (ZS),y
        lda #COL_HELP
        sta (ZC),y
        iny
        bne -
+
.endif
        rts


flash_tick
        lda flash_t
        beq +
        dec flash_t
        bne +
        ldx flash_item
        lda #1
        sta it_dirty,x
+       rts

; ---- item state ---------------------------------------------------------
; X = item -> A/Z: nonzero when greyed out by the master switch. Keeps X, Y.
is_disabled
.if MASTER_IDX != $ff
        lda it_gated,x          ; 1 = gated by the master switch
        cmp #1
        bne +
        lda tm_values+MASTER_IDX
        eor #1
        rts
+
.endif
        lda #0
        rts

; X = item -> A/Z: nonzero when the cursor may rest on it. Keeps X, Y.
selectable
        lda it_type,x
        beq +
        lda it_gated,x          ; 2 = read-only value (shown, never selected)
        cmp #2
        beq _ro
        jsr is_disabled
        eor #1
+       rts
_ro     lda #0
        rts

; ---- input --------------------------------------------------------------
; cur_s = direction/fire/return bits, cur_k = matrix code (row*8+col) or $ff
read_input
        lda #$ff                ; port A drives all rows high: no key reaches
        sta $dc02               ; $dc01, so it shows joystick 1 only
        sta $dc00
        sta cur_k
        lda $dc00               ; joystick 2 pulls port A pins low
        and $dc01
        eor #$ff
        and #$1f
        sta cur_s
        lda #0
        sta shift
        lda cur_s               ; a held joystick ghosts the matrix
        bne _keys_done
        ldy #0
_row    lda rowsel,y
        sta $dc00
        lda $dc01
        eor #$ff
        beq _next
        sta tmp
        tya
        asl
        asl
        asl
        sta code
        ldx #8
-       lsr tmp
        bcc _nob
        lda code
        cmp #$0f
        beq _sh
        cmp #$34
        beq _sh
        sta cur_k
        jmp _nob
_sh     lda #1
        sta shift
_nob    inc code
        dex
        bne -
_next   iny
        cpy #8
        bne _row
        lda #$ff
        sta $dc00
_keys_done
.if TEST_HOOKS
        lda tm_inject_key
        cmp #$ff
        beq +
        sta cur_k
+
.endif
        lda cur_k               ; translate navigation keys
        cmp #$07                ; CRSR down / up
        bne +
        lda #B_DOWN
        ldx shift
        beq _nav
        lda #B_UP
        bne _nav
+       cmp #$02                ; CRSR right / left
        bne +
        lda #B_RIGHT
        ldx shift
        beq _nav
        lda #B_LEFT
        bne _nav
+       cmp #$3c                ; space
        bne +
        lda #B_FIRE
        bne _nav
+       cmp #$01                ; return
        bne +
        lda #B_RETURN
_nav    ora cur_s
        sta cur_s
        lda #$ff
        sta cur_k
+       rts

rowsel  .byte $fe,$fd,$fb,$f7,$ef,$df,$bf,$7f
reg_lo  .byte <SAVEREGS
reg_hi  .byte >SAVEREGS

handle_input
        lda prev_s
        eor #$ff
        and cur_s
        sta new_s
        lda cur_s
        cmp prev_s
        bne _rr
        and #DIRMASK
        beq _rr
        inc rep_cnt
        lda rep_cnt
        cmp #REP_DELAY
        bcc _rd
        lda #REP_DELAY-REP_RATE
        sta rep_cnt
        lda cur_s
        and #DIRMASK
        ora new_s
        sta new_s
        jmp _rd
_rr     lda #0
        sta rep_cnt
_rd     lda cur_s
        sta prev_s
        lda cur_k               ; hotkey on a fresh press
        cmp prev_k
        sta prev_k
        beq _nohot
        cmp #$ff
        beq _nohot
        ldx #NUM_ITEMS-1
-       cmp it_key,x
        beq +
        dex
        bpl -
        bmi _nohot
+       jsr selectable
        beq _nohot
        jsr set_sel
        jmp activate
_nohot  lda new_s
        and #B_RETURN
        beq +
.if START_IDX != $ff
        ldx #START_IDX
        jmp do_exit
.endif
+       lda new_s
        and #B_FIRE
        beq +
        ldx sel
        jmp activate
+       lda new_s
        and #B_UP
        beq +
        lda #$ff
        jmp move_sel
+       lda new_s
        and #B_DOWN
        beq +
        lda #1
        jmp move_sel
+       lda new_s
        and #B_LEFT
        beq +
        lda #$ff
        jmp change
+       lda new_s
        and #B_RIGHT
        beq +
        lda #1
        jmp change
+       rts

; X = item: run an action or step a value forward
activate
        lda it_type,x
        cmp #T_ACTION
        bcs do_exit
        lda #1
        jmp change
do_exit lda it_ret,x
        sta tm_result
        lda #1
        sta exit_flag
        rts

; A = +1 / -1 : move the cursor to the next selectable item, wrapping
move_sel
        sta tmpdir
        ldx sel
        ldy #NUM_ITEMS
_mv     txa
        clc
        adc tmpdir
        tax
        cpx #NUM_ITEMS
        bcc +
        ldx #0
        lda tmpdir
        bpl +
        ldx #NUM_ITEMS-1
+       jsr selectable
        bne set_sel
        dey
        bne _mv
        rts

; X = new cursor item
set_sel cpx sel
        beq +
        lda #1
        ldy sel
        sta it_dirty,y
        stx sel
        sta it_dirty,x
        sta help_dirty
+       rts

; A = +1 / -1 : change the value under the cursor
change  sta tmpdir
        ldx sel
        lda it_type,x
        cmp #T_ACTION
        bcs _cdone
        cmp #T_NUMBER
        bcs _numch
        lda tm_values,x
        eor #1
        jmp _cst
_numch  lda tmpdir
        bmi _dec
        lda tm_values,x
        cmp it_max,x
        bcc +
        lda it_min,x
        jmp _cst
+       adc #1
        jmp _cst
_dec    lda tm_values,x
        cmp it_min,x
        beq +
        bcc +
        sbc #1
        jmp _cst
+       lda it_max,x
_cst    sta tm_values,x
        lda #1
        sta it_dirty,x
        stx flash_item
        lda #FLASH_FRAMES
        sta flash_t
.if MASTER_IDX != $ff
        cpx #MASTER_IDX
        bne _cdone
        ldy #NUM_ITEMS-1
        lda #1
-       sta it_dirty,y
        dey
        bpl -
.endif
_cdone  rts

; ---- cursor bar (7 x-expanded multicolour sprites behind the text) -------
.if CURSOR_SPRITES
bar_target
        ldx sel
        lda it_row,x
        asl
        asl
        asl
        clc
        adc #BAR_Y0
        rts

update_bar
        jsr bar_target
        sta tmp
        lda bar_y
        cmp tmp
        beq _set
        bcc _down
        sbc tmp
        lsr
        adc #0
        sta tmpdir
        lda bar_y
        sec
        sbc tmpdir
        sta bar_y
        jmp _set
_down   lda tmp
        sec
        sbc bar_y
        lsr
        adc #0
        clc
        adc bar_y
        sta bar_y
_set    lda bar_y
        sta $d001
        sta $d003
        sta $d005
        sta $d007
        sta $d009
        sta $d00b
        sta $d00d
        rts

init_sprites
        ldx #63
-       lda bar_shape,x
        sta SPRITE_ADDR,x
        dex
        bpl -
        ldx #6
-       lda #SPRITE_PTR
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
        bpl -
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
.endif

.if TITLE_SHIMMER
shimmer dec sh_cnt
        bpl +
        lda #2
        sta sh_cnt
        inc sh_phase
        ldx #39
-       txa
        clc
        adc sh_phase
        and #15
        tay
        lda sh_tab,y
        sta $d800+TITLE_ROW*40,x
        dex
        bpl -
+       rts
.endif

; ---- variables ----------------------------------------------------------
sel        .byte FIRST_SEL
.if TEST_HOOKS
tm_inject_key .byte $ff
.endif
it_dirty   .fill NUM_ITEMS, 0
zpsave     .fill 6, 0
regsave    .fill len(SAVEREGS), 0
sv01       .byte 0
cur_s      .byte 0
prev_s     .byte 0
new_s      .byte 0
cur_k      .byte 0
prev_k     .byte 0
shift      .byte 0
code       .byte 0
rep_cnt    .byte 0
tmp        .byte 0
tmpdir     .byte 0
tmpcol     .byte 0
cur        .byte 0
flash_item .byte $ff
flash_t    .byte 0
help_dirty .byte 0
exit_flag  .byte 0
digbuf     .fill 3, 0
bar_y      .byte 0
sh_cnt     .byte 0
sh_phase   .byte 0
