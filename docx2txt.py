"""DOCX → 평문. 문단 하나가 한 줄이 된다.

    python3 docx2txt.py <파일.docx> > 추출본/<지부>_<연도>.txt

pdftotext와 달리 문단이 물리적으로 쪼개지지 않아 줄 잇기가 필요 없다.
표 안의 문단은 셀 단위로 탭을 끼워 한 줄로 낸다.
"""
import re
import sys
import zipfile
from html import unescape

RE_PARA = re.compile(r'<w:p[ >].*?</w:p>|<w:tbl>.*?</w:tbl>', re.S)
RE_ROW = re.compile(r'<w:tr[ >].*?</w:tr>', re.S)
RE_CELL = re.compile(r'<w:tc>.*?</w:tc>', re.S)
RE_TAG = re.compile(r'<[^>]+>')


def text_of(xml):
    # w:br / w:tab 은 공백으로 바꾸고 나머지 태그는 지운다
    xml = re.sub(r'<w:(br|tab)\b[^>]*/?>', ' ', xml)
    txt = RE_TAG.sub('', xml).replace('\xa0', ' ')
    # 본문의 <2024.09.23. 신설> 같은 표기는 XML에서 &lt;…&gt;로 저장돼 있다
    return unescape(txt).strip()


def convert(path):
    doc = zipfile.ZipFile(path).read('word/document.xml').decode('utf-8')
    body = doc[doc.index('<w:body>'):] if '<w:body>' in doc else doc
    out = []
    for m in RE_PARA.finditer(body):
        chunk = m.group(0)
        if chunk.startswith('<w:tbl'):
            for row in RE_ROW.finditer(chunk):
                cells = [text_of(c.group(0)) for c in RE_CELL.finditer(row.group(0))]
                line = '\t'.join(c for c in cells if c)
                if line.strip():
                    out.append(line)
        else:
            t = text_of(chunk)
            if t:
                out.append(t)
    return '\n'.join(out)


if __name__ == '__main__':
    import signal
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    sys.stdout.write(convert(sys.argv[1]) + '\n')
