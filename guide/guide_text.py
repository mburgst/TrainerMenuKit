"""Turn the instruction text of a trainer menu into KickAssembler data.

Text file: '=== TITLE' starts a page, '# text' is a heading, '//' a comment line.
Rows are at most 38 characters, a page has at most 20 rows. '<-' is the left-arrow key.
With pack=True the text is packed with byte pairs (the reader unpacks it on the fly).
"""
from collections import Counter
from pathlib import Path

WIDTH, ROWS = 38, 20
LINE, TITLE, HEAD, END, NEWLINE = 0xfb, 0xfc, 0xfd, 0xfe, 0xff
FIRST, LAST = 0x41, 0xfa
FOOTER = 'LEFT/RIGHT PAGE  SPACE NEXT  FIRE MENU'


def codes(text):
    out = []
    for ch in text.upper().replace('<-', '\x1f'):
        o = ord(ch)
        if 'A' <= ch <= 'Z':
            out.append(o - 64)
        elif ch == '\x1f' or 32 <= o <= 63:
            out.append(o)
        else:
            raise ValueError('no screen code for %r in %r' % (ch, text))
    return out


def read_pages(path):
    pages = []
    for raw in Path(path).read_text(encoding='ascii').splitlines():
        line = raw.rstrip()
        if line.startswith('//'):
            continue
        if line.startswith('=== '):
            pages.append((line[4:], []))
        elif pages:
            pages[-1][1].append(line)
        elif line:
            raise ValueError('text before the first page: ' + line)
    for title, rows in pages:
        while rows and not rows[-1]:
            rows.pop()
        if len(rows) > ROWS:
            raise ValueError('page %s has %d rows, limit %d' % (title, len(rows), ROWS))
        for row in rows:
            if len(codes(row[2:] if row.startswith('# ') else row)) > WIDTH:
                raise ValueError('row too long on page %s: %s' % (title, row))
    return pages


def streams(path):
    pages = read_pages(path)
    out = []
    for n, (title, rows) in enumerate(pages, 1):
        number = '%d/%d' % (n, len(pages))
        s = [TITLE] + codes(title.ljust(WIDTH - len(number)) + number) + [NEWLINE]
        s += [LINE] + [0x40] * WIDTH + [NEWLINE]
        for row in rows + [''] * (ROWS + 1 - len(rows)):
            s += [HEAD] + codes(row[2:]) if row.startswith('# ') else codes(row)
            s.append(NEWLINE)
        s += [LINE] + [0x40] * WIDTH + [NEWLINE] + codes(FOOTER) + [END]
        out.append(s)
    return out


def pack(pages):
    """Byte-pair packing; returns (pages, pairs)."""
    pairs = []
    while FIRST + len(pairs) <= LAST:
        count = Counter()
        for s in pages:
            i, last = 0, None
            for i in range(len(s) - 1):
                pair = (s[i], s[i + 1])
                if s[i] >= LINE or s[i + 1] >= LINE:
                    last = None
                elif pair == last and s[i] == s[i + 1]:
                    last = None                     # aaa holds one aa
                else:
                    count[pair] += 1
                    last = pair
        if not count:
            break
        pair, uses = max(count.items(), key=lambda kv: (kv[1], (-kv[0][0], -kv[0][1])))
        if uses < 4:                                # a pair costs two bytes
            break
        token = FIRST + len(pairs)
        pairs.append(pair)
        new = []
        for s in pages:
            t, i = [], 0
            while i < len(s):
                if i + 1 < len(s) and (s[i], s[i + 1]) == pair:
                    t.append(token)
                    i += 2
                else:
                    t.append(s[i])
                    i += 1
            new.append(t)
        pages = new
    return pages, pairs


def unpack(stream, pairs):
    out = []
    for c in stream:
        out += unpack(pairs[c - FIRST], pairs) if FIRST <= c <= LAST else [c]
    return out


def rows(values):
    return ''.join('    .byte ' + ','.join('$%02x' % v for v in values[i:i + 16]) + '\n' for i in range(0, len(values), 16))


def write(source, out, packed=True, first_part=None):
    """Write guide-config/-tables/-text1/-text2.asm; text1 holds at most first_part bytes."""
    out = Path(out)
    plain = streams(source)
    pages, pairs = pack(plain) if packed else (plain, [])
    assert [unpack(s, pairs) for s in pages] == plain
    parts, room = ([], []), first_part if first_part is not None else 1 << 16
    for n in sorted(range(len(pages)), key=lambda n: -len(pages[n])):
        if len(pages[n]) <= room:
            parts[0].append(n)
            room -= len(pages[n])
        else:
            parts[1].append(n)
    (out / 'guide-config.asm').write_text('.const GUIDE_PAGES = %d\n.const GUIDE_PACKED = %d\n' % (len(pages), packed))
    names = ['guide_text_%d' % n for n in range(len(pages))]
    # guide_left/right stay (empty) in plain text: the assembler wants to know them
    text = 'guide_page_lo: .byte ' + ', '.join('<' + n for n in names) + '\n'
    text += 'guide_page_hi: .byte ' + ', '.join('>' + n for n in names) + '\n'
    text += 'guide_left:\n' + rows([a for a, _ in pairs]) + 'guide_right:\n' + rows([b for _, b in pairs])
    (out / 'guide-tables.asm').write_text(text)
    for k in (0, 1):
        (out / ('guide-text%d.asm' % (k + 1))).write_text(''.join(names[n] + ':\n' + rows(pages[n]) for n in sorted(parts[k])))
    return dict(pages=len(pages), plain=sum(map(len, plain)), text=[sum(len(pages[n]) for n in p) for p in parts],
                tables=2 * len(pairs) + 2 * len(pages))


if __name__ == '__main__':
    import sys
    print(write(sys.argv[1], sys.argv[2]))
