"""지부 단협 텍스트(pdftotext -layout 출력) → 조문 JSON.

    python3 branch_parse.py                    # A지부 2024
    python3 branch_parse.py <txt> <출력.json> <지부명> <연도>

모범단협(build_tree.py)과 같은 스키마를 낸다. 다른 점은 지부 단협에는
개정 이력(<신설 …><개정 …>)이 붙는다는 것 — 이건 별도 필드로 뺀다.

A지부 기준으로 만들었다. 두 번째 지부에서 공통점이 드러나면 build_tree.py와
함께 모듈로 묶는다.
"""
import json
import os
import re
import sys

from build_tree import circled, PARA_NO, SUBITEM_ORDER

# 지부별 설정. 기대값은 원본을 직접 세어 확인한 수치다.
# 아래 둘은 실제 분석에서 나온 형태를 익명화한 예시다. 새 문서를 붙일 때는
# 원본을 세어 expect를 채운다 — 이 수치가 파싱이 조용히 깨지는 것을 막는다.
BRANCHES = {
    'A지부_2024': {
        'branch': 'A지부', 'year': '2024',
        # 조 번호와 【 사이에 공백이 들어간 조가 있다(제82조 【…】).
        # 정규식이 그 공백을 안 받으면 조 2개를 통째로 놓친다.
        'expect': {'chapters': 12, 'articles': 123, 'last_article': 123,
                   'missing_articles': []},
    },
    'B지부_2024': {
        'branch': 'B지부', 'year': '2024',
        # 가지번호 조가 6개 있다(제50조의1 등). 본조 106 + 가지 6 + 부칙 3 = 115.
        # 장은 13개지만 부칙이 별도 장으로 잡혀 14가 된다.
        'expect': {'chapters': 14, 'articles': 115, 'last_article': 106,
                   'missing_articles': []},
    },
}

SRC = DST = BRANCH = YEAR = None
EXPECT = {}

RE_CHAPTER = re.compile(r'^제\s*(\d+)\s*장\s+(.+)$')
# 가지번호 조를 받는다(B지부 제50조의1). 조 번호와 【 사이 공백도 허용해야
# 하는데, A지부 제82조가 '제82조 【…】' 형태라 이걸 빠뜨리면 조를 통째로 놓친다.
RE_ARTICLE = re.compile(r'^제(\d+)조(?:의(\d+))?\s*【\s*(.*?)\s*】\s*(.*)$')
RE_PARAGRAPH = re.compile(r'^([%s])\s*(.*)$' % ''.join(PARA_NO))
# 호는 1~2자리로 제한한다. 이어지는 줄에 남은 개정일자('2018.9.21.>')가
# 호로 오인되는 것을 막기 위해서다.
RE_ITEM = re.compile(r'^(\d{1,2})\s*[.)]\s*(.+)$')
RE_SUBITEM = re.compile(r'^([%s])\s*[.)]\s*(.+)$' % SUBITEM_ORDER)
# 지부마다 순서가 다르다. A지부는 <신설 1988.1.1.>, B지부는 <2022.09.15. 신설>
RE_REVISION = re.compile(r'<\s*(?:(신설|개정|삭제)\s*([0-9./\s]*)'
                         r'|([0-9./\s]+?)\s*(신설|개정|삭제))\s*>')


def load(path):
    """본문 줄만 돌려준다. 표지·목차는 버린다."""
    lines = open(path).read().split('\n')
    # 목차의 '전 문 ……… 1' 이 아니라, 본문 첫 페이지의 '전  문' 제목을 경계로 삼는다
    start = next(i for i, x in enumerate(lines)
                 if x.replace('\f', '').replace(' ', '') == '전문')
    body = restore_quotes('\n'.join(lines[start + 1:]))
    return body.replace('\f', '').split('\n')


BROKEN_QUOTE = chr(0xF000)   # PDF에서 유니코드 매핑이 없어 깨진 따옴표


def restore_quotes(text):
    """깨진 따옴표를 되살린다.

    원본이 큰따옴표를 쓴다는 건 같은 문서 서명란의 "의료원" 표기로 확인했다.
    폰트가 달라 일부 구간만 유니코드 매핑이 없어 깨졌다.
    문서 전체를 한 번에 훑으며 홀수번째를 여는 따옴표로 본다 — 구간 길이로
    쌍을 잡으면 긴 인용구에서 짝이 어긋난다.
    """
    out, opening = [], True
    for ch in text:
        if ch == BROKEN_QUOTE:
            out.append('\u201c' if opening else '\u201d')
            opening = not opening
        else:
            out.append(ch)
    return ''.join(out)


def split_revisions(text):
    """문구에 붙은 <신설 …><개정 …>을 떼어 따로 돌려준다. 표기 순서는 지부마다 다르다."""
    revs = []
    for k1, d1, d2, k2 in RE_REVISION.findall(text):
        kind, date = (k1, d1) if k1 else (k2, d2)
        revs.append(('%s %s' % (kind, date.strip())).strip())
    return RE_REVISION.sub('', text).strip(), revs


def parse(lines):
    doc = {'title': '%s 단체협약' % BRANCH, 'branch': BRANCH, 'year': YEAR,
           'preamble': '', 'chapters': []}
    chapter = section = article = cur = None
    seen_ids = set()
    para_no = item_no = 0
    next_sub = 0          # 목(가·나·다)은 순서를 추적해 오탐을 막는다
    notes = []

    def new_chapter(no, title):
        # 지부마다 '부 칙', '부   칙'처럼 자간이 다르다 — 공백을 지우고 판정한다
        app = title.replace(' ', '') == '부칙'
        cid = 'ch-app' if app else 'ch-%d' % no
        c = {'no': no, 'title': title, 'appendix': app, 'id': cid, 'sections': []}
        s = {'no': None, 'title': '', 'id': '%s-sec-0' % cid, 'articles': []}
        c['sections'].append(s)
        doc['chapters'].append(c)
        return c, s

    def add(block):
        nonlocal cur
        if article is None:
            notes.append(block['text'])
            cur = None
        else:
            article['blocks'].append(block)
            cur = block
        return cur

    for raw in lines:
        line = raw.strip()
        if not line:
            continue

        m = RE_CHAPTER.match(line)
        if m and '…' not in line:
            chapter, section = new_chapter(int(m.group(1)), m.group(2).strip())
            article, cur, next_sub = None, None, 0
            continue

        # 장 없이 '부칙'만 단독으로 오는 지부가 있다(B지부). 이 줄을 못 잡으면
        # 부칙 제1~3조가 앞 장에 붙어 본조 번호와 충돌한다.
        if line.replace(' ', '') == '부칙':
            chapter, section = new_chapter(None, '부칙')
            article, cur, next_sub = None, None, 0
            continue

        m = RE_ARTICLE.match(line)
        if m:
            if section is None:                     # 장 선언 전에 조가 나오는 경우 대비
                chapter, section = new_chapter(0, '')
            no, sub = int(m.group(1)), m.group(2)
            label = '제%d조의%s' % (no, sub) if sub else '제%d조' % no
            aid = 'art-%d' % no + ('-%s' % sub if sub else '')
            # 부칙이 번호를 1부터 다시 시작하는 지부가 있다(B지부). 그때만
            # art-app- 접두사를 붙인다. A지부처럼 부칙이 본조 번호를 이어가면
            # 기존 ID를 그대로 둬야 이미 매긴 판정과 어긋나지 않는다.
            if aid in seen_ids:
                aid = 'art-app-%d' % no + ('-%s' % sub if sub else '')
            seen_ids.add(aid)
            article = {'no': no, 'sub': int(sub) if sub else None, 'label': label,
                       'title': m.group(3), 'id': aid,
                       'appendix': chapter['appendix'], 'chapter': chapter['no'],
                       'section': None, 'title_revisions': [], 'revisions': [],
                       'blocks': []}
            section['articles'].append(article)
            para_no = item_no = next_sub = 0
            cur = None
            rest, revs = split_revisions(m.group(4))
            article['title_revisions'] = revs
            if rest:
                # 조 제목 뒤에 바로 본문이 오는 형태. 항 번호가 없는 단항 조문이다
                para_no = 1
                cur = add({'kind': 'para', 'no': 1, 'text': rest,
                           'id': '%s-p1' % aid})
            continue

        if chapter is None:                          # 제1장 앞 = 전문
            doc['preamble'] += (' ' if doc['preamble'] else '') + line
            continue

        m = RE_PARAGRAPH.match(line)
        if m and article is not None:
            para_no = PARA_NO[m.group(1)]
            item_no = next_sub = 0
            cur = add({'kind': 'para', 'no': para_no, 'text': m.group(2).strip(),
                       'id': '%s-p%d' % (article['id'], para_no)})
            continue

        m = RE_ITEM.match(line)
        if m and article is not None:
            item_no = int(m.group(1))
            next_sub = 0
            cur = add({'kind': 'item', 'no': item_no, 'text': m.group(2).strip(),
                       'id': '%s-p%d-i%d' % (article['id'], para_no, item_no)})
            continue

        m = RE_SUBITEM.match(line)
        # '다. 그러나…' 처럼 이어지는 문장이 목으로 오인되지 않도록,
        # 기대하는 다음 글자(가→나→다…)일 때만 목으로 본다
        if m and article is not None and m.group(1) == SUBITEM_ORDER[next_sub]:
            next_sub += 1
            cur = add({'kind': 'subitem', 'no': m.group(1), 'text': m.group(2).strip(),
                       'id': '%s-p%d-i%d-%s' % (article['id'], para_no, item_no,
                                                m.group(1))})
            continue

        # 어느 마커도 아니면 직전 블록의 이어지는 줄이다.
        # PDF는 한 문단이 물리적으로 2~4줄에 걸쳐 있다.
        if cur is not None:
            cur['text'] = (cur['text'] + ' ' + line).strip()
        elif article is not None:
            cur = add({'kind': 'note', 'text': line})
        else:
            notes.append(line)

    # 개정 이력은 문단 끝에 붙어 있다. 블록별로 떼되 원본은 블록에 남긴다 —
    # 조 단위로 합치면서 중복을 지우면 "어느 항이 언제 신설됐는지"가 사라진다.
    for c in doc['chapters']:
        for s in c['sections']:
            for a in s['articles']:
                for b in a['blocks']:
                    b['text'], b['revisions'] = split_revisions(b['text'])
                # 조 단위 revisions는 파생값이다. 원본은 title_revisions와
                # 각 블록의 revisions에 있다 — 검증은 그쪽을 센다
                a['revisions'] = sorted(set(a['title_revisions']) |
                                        {r for b in a['blocks'] for r in b['revisions']})
    return doc, notes


def verify(doc, notes, src_text):
    squeeze = lambda s: re.sub(r'[\s]', '', s)
    arts, kept = [], [doc['preamble']]
    for c in doc['chapters']:
        kept.append('제%d장%s' % (c['no'], c['title']) if c['no'] else c['title'])
        for s in c['sections']:
            for a in s['articles']:
                arts.append(a)
                kept.append('%s【%s】' % (a['label'], a['title']))
                kept += a['title_revisions']
                for b in a['blocks']:
                    kept += b.get('revisions', [])
                    if b['kind'] == 'para':
                        kept.append(circled(b['no']) + b['text'])
                    elif b['kind'] == 'item':
                        kept.append('%d.%s' % (b['no'], b['text']))
                    elif b['kind'] == 'subitem':
                        kept.append('%s.%s' % (b['no'], b['text']))
                    else:
                        kept.append(b['text'])
    # 개정 이력은 '<신설 1988.1.1.>' → '신설 1988.1.1.' 로 꺾쇠가 빠지므로 그만큼 보정
    nrev = sum(len(a['title_revisions']) for a in arts) + \
        sum(len(b.get('revisions', [])) for a in arts for b in a['blocks'])
    chars = len(squeeze(''.join(kept))) + 2 * nrev
    # 번호 연속성은 본조만 본다. 가지번호(제50조의1)와 번호를 다시 시작하는
    # 부칙(art-app-)은 별도 계열이다
    nums = [a['no'] for a in arts
            if not a['id'].startswith('art-app-') and not a.get('sub')]
    ratio = chars / max(1, len(squeeze(src_text)))

    checks = [('장', len(doc['chapters']), EXPECT['chapters']),
              ('조', len(arts), EXPECT['articles']),
              ('마지막 조 번호', max(nums) if nums else 0, EXPECT['last_article'])]
    ok = True
    print('검증 — %s %s' % (BRANCH, YEAR))
    for name, got, want in checks:
        ok &= got == want
        print('  %s %-14s %4d  (기대 %d)' % ('✓' if got == want else '✗', name, got, want))

    gaps = [n for n in range(1, EXPECT['last_article'] + 1) if n not in set(nums)]
    dups = sorted({n for n in nums if nums.count(n) > 1})
    good = gaps == EXPECT['missing_articles'] and not dups
    ok &= good
    print('  %s %-14s %s' % ('✓' if good else '✗', '조 번호',
                             '결번 %s 외 빠짐·중복 없음' % gaps if good
                             else '빠짐=%s 중복=%s' % (gaps, dups)))

    ok &= ratio >= 0.99
    print('  %s %-14s %.1f%%  (기대 99%% 이상)' % ('✓' if ratio >= 0.99 else '✗',
                                                '원문 보존율', ratio * 100))
    print('  · 개정 이력 %d건, 계층 없는 줄 %d개' % (nrev, len(notes)))
    return bool(ok)


def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    name = sys.argv[1] if len(sys.argv) > 1 else 'A지부_2024'
    if name not in BRANCHES:
        print('알 수 없는 지부: %s (%s 중 하나)' % (name, ', '.join(BRANCHES)),
              file=sys.stderr)
        return 2
    cfg = BRANCHES[name]
    globals().update(SRC='추출본/%s.txt' % name, DST='산출물/%s.json' % name,
                     BRANCH=cfg['branch'], YEAR=cfg['year'], EXPECT=cfg['expect'])
    src, dst = SRC, DST
    lines = load(src)
    doc, notes = parse(lines)

    if not verify(doc, notes, '\n'.join(lines)):
        print('\n검증 실패 — 산출물을 쓰지 않았다.', file=sys.stderr)
        return 1

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, 'w') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print('\n생성: %s' % dst)
    return 0


if __name__ == '__main__':
    sys.exit(main())
