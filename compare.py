"""지부 단협 ↔ 모범단협 매칭 후보 생성.

    python3 compare.py            # 산출물/매칭후보.json 생성

문자 유사도만으로는 조문을 짝지을 수 없다. 실험해보면 '조합 전임자'처럼
제목이 같은 것은 잡지만 '유니온숍 제도' ↔ '비조합원 범위' 같은 의미 대응은
놓치고, '경조휴가'가 '특별휴가' + '경조금' 둘로 갈리는 것도 못 본다.

그래서 이 스크립트는 **판정하지 않는다.** 지부 조문마다 모범단협 후보를
상위 N개로 좁혀줄 뿐이고, 실제 대응 여부와 수준 판정은 사람(또는 LLM)이
조문을 읽고 한다. 좁혀주는 것만으로도 316개를 5개로 줄인다.

방향은 지부 → 모범이다. 지부 조문이 123개로 모범 316개보다 적어 판정 횟수가
적고, 지부 조문 하나가 모범 여러 조를 아우르는 경우도 자연스럽게 담긴다.
어느 지부 조문에도 안 걸린 모범 조항이 곧 '미대응'이다.
"""
import json
import os
import re
import sys

STD = '산출물/모범단협.json'
TOPN = 5

NOISE = re.compile(r'[\s·,.()\[\]{}【】「」“”\'"/~-]')


def flat(doc):
    return [dict(a, _chapter=c['title'], _section=s['title'])
            for c in doc['chapters'] for s in c['sections'] for a in s['articles']]


def norm(s):
    return NOISE.sub('', s)


def grams(s, n):
    s = norm(s)
    return {s[i:i + n] for i in range(max(0, len(s) - n + 1))}


def body_text(a):
    return a['title'] + ' ' + ' '.join(b.get('text', '') for b in a['blocks'])


def jaccard(x, y):
    return len(x & y) / len(x | y) if x or y else 0.0


def containment(x, y):
    """짧은 쪽이 긴 쪽에 얼마나 담겨 있는가. 조문 길이 차가 커서 자카드만으로는
    묻히기 때문에 함께 본다."""
    return len(x & y) / min(len(x), len(y)) if x and y else 0.0


def score(branch_art, std_art):
    t = jaccard(grams(branch_art['title'], 2), grams(std_art['title'], 2))
    b3 = grams(body_text(branch_art), 3), grams(body_text(std_art), 3)
    b = max(jaccard(*b3), containment(*b3))
    return round(t * 2 + b, 4), round(t, 3), round(b, 3)


def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    name = sys.argv[1] if len(sys.argv) > 1 else 'A지부_2024'
    dst = '산출물/매칭후보_%s.json' % name          # 지부별로 나눠 쓴다
    bdoc = json.load(open('산출물/%s.json' % name))
    sdoc = json.load(open(STD))
    barts, sarts = flat(bdoc), flat(sdoc)

    out = {'branch': bdoc.get('branch'), 'year': bdoc.get('year'),
           'branch_articles': len(barts), 'std_articles': len(sarts), 'items': []}

    for b in barts:
        ranked = sorted(((score(b, s), s) for s in sarts), key=lambda x: -x[0][0])[:TOPN]
        out['items'].append({
            'branch_id': b['id'], 'branch_no': b['no'], 'branch_title': b['title'],
            'branch_chapter': b['_chapter'],
            'branch_text': body_text(b),
            'candidates': [{'std_id': s['id'], 'std_no': s['no'], 'std_title': s['title'],
                            'std_chapter': s['_chapter'], 'std_section': s['_section'],
                            'combined': sc[0], 'title_sim': sc[1], 'body_sim': sc[2],
                            'std_text': body_text(s)} for sc, s in ranked],
            # 아래는 사람이 채운다
            'verdict': None,        # matched | branch_only | unclear
            'matched_std_ids': [],
            'level': None,          # 미달 | 충족 | 상회 | 판단보류
            'reason': '',
        })

    os.makedirs('산출물', exist_ok=True)
    json.dump(out, open(dst, 'w'), ensure_ascii=False, indent=1)

    top = [it['candidates'][0] for it in out['items']]
    print('지부 조문 %d개 → 각 모범단협 후보 상위 %d개' % (len(barts), TOPN))
    print('  1순위 후보의 제목 유사도 분포')
    for lo, hi, lab in ((0.8, 1.01, '0.8 이상 (제목 거의 동일)'),
                        (0.5, 0.8, '0.5~0.8'), (0.25, 0.5, '0.25~0.5'),
                        (0.0, 0.25, '0.25 미만 (제목만으로는 판단 불가)')):
        n = sum(1 for c in top if lo <= c['title_sim'] < hi)
        print('    %-26s %3d개' % (lab, n))
    print('\n생성: %s  ← 여기에 verdict/level/reason을 채워 넣는다' % dst)
    return 0


if __name__ == '__main__':
    sys.exit(main())
