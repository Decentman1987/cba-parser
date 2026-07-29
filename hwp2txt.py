"""HWP 5.x -> plain text. 순수 표준 라이브러리 OLE/CFB 파서 + 레코드 파서."""
import struct, sys, zlib

def read_ole(path):
    d = open(path, 'rb').read()
    assert d[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', 'not OLE'
    ssz = 1 << struct.unpack_from('<H', d, 30)[0]
    msz = 1 << struct.unpack_from('<H', d, 32)[0]
    dir_start = struct.unpack_from('<I', d, 48)[0]
    cutoff = struct.unpack_from('<I', d, 56)[0]
    mini_start, _ = struct.unpack_from('<II', d, 60)
    difat_start, difat_cnt = struct.unpack_from('<II', d, 68)

    sect = lambda n: d[512 + n * ssz: 512 + (n + 1) * ssz]

    # DIFAT: 헤더 109개 + 추가 섹터 체인
    difat = list(struct.unpack_from('<109I', d, 76))
    s = difat_start
    for _ in range(difat_cnt):
        if s >= 0xFFFFFFFE: break
        blk = sect(s)
        difat += list(struct.unpack_from('<%dI' % (ssz // 4 - 1), blk, 0))
        s = struct.unpack_from('<I', blk, ssz - 4)[0]

    fat = []
    for f in difat:
        if f >= 0xFFFFFFFE: continue
        fat += list(struct.unpack_from('<%dI' % (ssz // 4), sect(f), 0))

    def chain(start, fat_tbl):
        out, n, seen = [], start, set()
        while n < 0xFFFFFFFE and n not in seen:
            seen.add(n); out.append(n); n = fat_tbl[n]
        return out

    dir_data = b''.join(sect(n) for n in chain(dir_start, fat))
    entries = []
    for i in range(len(dir_data) // 128):
        e = dir_data[i * 128:(i + 1) * 128]
        nlen = struct.unpack_from('<H', e, 64)[0]
        name = e[:max(0, nlen - 2)].decode('utf-16-le', 'replace')
        typ = e[66]
        start, size = struct.unpack_from('<IQ', e, 116)
        entries.append((name, typ, start, size))

    # mini stream = root entry(0)의 스트림
    minifat_data = b''.join(sect(n) for n in chain(mini_start, fat))
    minifat = list(struct.unpack_from('<%dI' % (len(minifat_data) // 4), minifat_data, 0))
    ministream = b''.join(sect(n) for n in chain(entries[0][2], fat))

    def stream(start, size):
        if size < cutoff:
            return b''.join(ministream[n * msz:(n + 1) * msz] for n in chain(start, minifat))[:size]
        return b''.join(sect(n) for n in chain(start, fat))[:size]

    return {name: stream(st, sz) for name, typ, st, sz in entries if typ == 2}


# 컨트롤 문자: 8 WCHAR(16바이트) 차지하는 코드들
WIDE = set([1,2,3,4,5,6,7,8,9,11,12,14,15,16,17,18,19,20,21,22,23])

def para_text(data):
    out, i = [], 0
    while i + 1 < len(data):
        c = struct.unpack_from('<H', data, i)[0]
        if c in WIDE:
            i += 16
        elif c == 13 or c == 10:
            out.append('\n'); i += 2
        elif c == 9:
            out.append('\t'); i += 2
        elif c < 32:
            i += 2
        else:
            out.append(chr(c)); i += 2
    return ''.join(out)


def records(buf):
    i = 0
    while i + 4 <= len(buf):
        h = struct.unpack_from('<I', buf, i)[0]
        tag, level, size = h & 0x3FF, (h >> 10) & 0x3FF, (h >> 20) & 0xFFF
        i += 4
        if size == 0xFFF:
            size = struct.unpack_from('<I', buf, i)[0]; i += 4
        yield tag, level, buf[i:i + size]
        i += size


def sections(path):
    """압축 해제된 BodyText 섹션들을 순서대로 돌려준다."""
    streams = read_ole(path)
    hdr = streams.get('FileHeader', b'')
    compressed = bool(struct.unpack_from('<I', hdr, 36)[0] & 1) if len(hdr) >= 40 else True
    for k in sorted((k for k in streams if k.startswith('Section')),
                    key=lambda k: int(k[7:] or 0)):
        yield zlib.decompress(streams[k], -15) if compressed else streams[k]


def main(path):
    text = []
    for raw in sections(path):
        for tag, level, data in records(raw):
            if tag == 67:  # HWPTAG_PARA_TEXT
                text.append(para_text(data))
    return ''.join(text)


if __name__ == '__main__':
    import signal
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # head 등으로 파이프할 때
    sys.stdout.write(main(sys.argv[1]))
