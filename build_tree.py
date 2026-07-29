"""모범단체협약 hwp → 조문 JSON + 트리 HTML.

    python3 build_tree.py

산출물은 `산출물/모범단협.json` 과 `산출물/모범단협_트리.html`.
검증 지표가 하나라도 어긋나면 산출물을 쓰지 않고 종료 코드 1로 끝난다.
"""
import html
import json
import os
import re
import struct
import sys

from hwp2txt import records, sections, para_text

SRC = '../보건의료노조 모범단체협약서(0515)완성본.hwp'
OUT = '산출물'
# 목차와 본문의 경계. 문서 제목('○○병원 현장협약')은 표 안에 들어 있어
# 본문 문단으로 안 잡힌다 — 그 다음 문단인 '전문'을 경계로 쓴다.
# 목차의 '전문' 항목도 표 안이라 여기 걸리지 않는다.
BODY_START = '전문'
TEXT_BODY_START = '○○병원 현장협약'   # 평문 기준 경계 (보존율 계산용)

# 기대값 — 원본 조사로 확인한 수치. 어긋나면 파싱이 깨진 것이다.
# 표는 문서 전체에 10개지만 5개는 표지·목차용이라 본문 표는 5개다.
EXPECT = {'chapters': 15, 'sections': 43, 'articles': 323, 'last_article': 316,
          'appendix': 7, 'tables': 5}

def circled(n):
    """항 번호 원문자 (1~50).

    유니코드가 한 덩어리가 아니라 ①~⑳ / ㉑~㉟ / ㊱~㊿ 세 구간으로 흩어져 있다.
    50을 넘으면 원문자가 없어 None을 준다.
    """
    if 1 <= n <= 20:
        return chr(0x2460 + n - 1)
    if 21 <= n <= 35:
        return chr(0x3251 + n - 21)
    if 36 <= n <= 50:
        return chr(0x32B1 + n - 36)
    return None


# 파싱은 관대하게 받는다 — 지부 단협이 어느 계열을 쓸지 모른다.
# 모범단협만 해도 ①(U+2460)과 ➀(U+2780)을 섞어 쓴다.
PARA_NO = {circled(n): n for n in range(1, 51)}
for _base in (0x2780, 0x2776):          # ➀ 계열, ❶ 계열 (각 1~10)
    PARA_NO.update({chr(_base + i): i + 1 for i in range(10)})

SUBITEM_ORDER = '가나다라마바사아자차카타파하'

# 산출물에서 뺄 줄. 원본 hwp는 건드리지 않고 여기서만 걸러낸다.
DROP_NOTES = {('art-7', '(선택)'), ('art-8', '(선택)')}

RE_CHAPTER = re.compile(r'^제(\d+)장\s*(.*)$')
RE_SECTION = re.compile(r'^제(\d+)절\s*(.*)$')
RE_ARTICLE = re.compile(r'^제(\d+)조\s*【\s*(.*?)\s*】\s*(.*)$')
RE_PARAGRAPH = re.compile(r'^([%s])\s*(.*)$' % ''.join(PARA_NO))
# 원본에 마침표 대신 쉼표를 쓴 호가 있다 ('3, 하향평가제도') — 둘 다 받는다
RE_ITEM = re.compile(r'^(\d{1,2})\s*[.,]\s*(.*)$')
RE_SUBITEM = re.compile(r'^([%s])\s*[.,]\s*(.*)$' % SUBITEM_ORDER)


# ─── hwp에서 본문 블록 뽑기 ────────────────────────────────────────────────

def iter_blocks(path):
    """본문을 ('para', 텍스트) / ('table', 표) 블록으로 순서대로 돌려준다.

    레코드 level로 본문과 표 셀을 가른다: level 0 문단이 본문, level 2 이하가
    표 안이다. 이 구분이 없으면 표 셀 값이 본문 문단 사이로 쏟아진다.
    """
    for raw in sections(path):
        para, table, cell = [], None, None

        def flush_para():
            t = ''.join(para).strip()
            para.clear()
            return ('para', t) if t else None

        for tag, level, data in records(raw):
            if tag == 66 and level == 0:          # PARA_HEADER — 본문 문단 시작
                b = flush_para()
                if b:
                    yield b
                if table:
                    yield ('table', table)
                    table, cell = None, None
            elif tag == 67 and level == 1:        # PARA_TEXT — 본문 텍스트
                para.append(para_text(data))
            elif tag == 71 and data[:4][::-1] == b'tbl ':   # CTRL_HEADER — 표
                b = flush_para()
                if b:
                    yield b
                table = {'rows': 0, 'cols': 0, 'cells': []}
            elif tag == 77 and table is not None:  # TABLE — 행·열 수
                table['rows'], table['cols'] = struct.unpack_from('<HH', data, 4)
            elif tag == 72 and level == 2 and table is not None:   # LIST_HEADER — 셀
                col, row, cs, rs = struct.unpack_from('<HHHH', data, 8)
                cell = {'r': row, 'c': col, 'rs': rs or 1, 'cs': cs or 1, 'lines': []}
                table['cells'].append(cell)
            elif tag == 67 and level >= 3 and cell is not None:    # 셀 안 텍스트
                t = para_text(data).strip()
                if t:
                    cell['lines'].append(t)

        b = flush_para()
        if b:
            yield b
        if table:
            yield ('table', table)


# ─── 계층 파싱 ────────────────────────────────────────────────────────────

def parse(blocks):
    doc = {'title': '보건의료노조 모범단체협약', 'date': '2023-05-15',
           'preamble': '', 'chapters': []}
    chapter = section = article = None
    para_no = item_no = 0
    notes = []          # 어느 계층에도 안 들어간 줄 — 사람이 훑어보라고 모은다
    started = False

    def new_chapter(no, title, appendix=False):
        c = {'no': no, 'title': title, 'appendix': appendix,
             'id': 'ch-app' if appendix else 'ch-%d' % no, 'sections': []}
        doc['chapters'].append(c)
        return c

    def new_section(no, title):
        # 절이 없는 장에도 기본 절을 하나 둔다 — 렌더링 분기를 없애기 위해
        s = {'no': no, 'title': title, 'articles': [],
             'id': '%s-sec-%s' % (chapter['id'], no if no else 0)}
        chapter['sections'].append(s)
        return s

    def add(block):
        """현재 조문에 블록을 붙인다. 조문 밖이면 note로 흘린다."""
        if article is None:
            notes.append(block.get('text', '[표]'))
        else:
            article['blocks'].append(block)

    for kind, payload in blocks:
        if kind == 'table':
            if started:
                add({'kind': 'table', 'rows': payload['rows'], 'cols': payload['cols'],
                     'cells': [{'r': c['r'], 'c': c['c'], 'rs': c['rs'], 'cs': c['cs'],
                                'text': '\n'.join(c['lines'])} for c in payload['cells']]})
            continue

        line = payload
        if not started:
            if line == BODY_START:
                started = True
            continue

        m = RE_CHAPTER.match(line)
        if m:
            chapter = new_chapter(int(m.group(1)), m.group(2).strip())
            section = new_section(None, '')
            article = None
            continue

        if line == '부칙':
            chapter = new_chapter(None, '부칙', appendix=True)
            section = new_section(None, '')
            article = None
            continue

        m = RE_SECTION.match(line)
        if m and chapter:
            # 장 직후 자동 생성한 빈 기본 절은 버린다
            if chapter['sections'] and not chapter['sections'][-1]['articles'] \
                    and chapter['sections'][-1]['no'] is None:
                chapter['sections'].pop()
            section = new_section(int(m.group(1)), m.group(2).strip())
            article = None
            continue

        m = RE_ARTICLE.match(line)
        if m and section is not None:
            no = int(m.group(1))
            aid = 'art-app-%d' % no if chapter['appendix'] else 'art-%d' % no
            article = {'no': no, 'title': m.group(2), 'id': aid,
                       'appendix': chapter['appendix'],
                       'chapter': chapter['no'], 'section': section['no'],
                       'blocks': []}
            section['articles'].append(article)
            para_no = item_no = 0
            # 제목 뒤에 본문이 이어 붙은 경우
            if m.group(3).strip():
                add({'kind': 'note', 'text': m.group(3).strip()})
            continue

        if chapter is None:      # 장이 시작되기 전 = 전문
            if line != '전문':
                doc['preamble'] += ('\n' if doc['preamble'] else '') + line
            continue

        m = RE_PARAGRAPH.match(line)
        if m and article is not None:
            para_no = PARA_NO[m.group(1)]
            item_no = 0
            add({'kind': 'para', 'no': para_no, 'text': m.group(2).strip(),
                 'id': '%s-p%d' % (article['id'], para_no)})
            continue

        m = RE_ITEM.match(line)
        if m and article is not None:
            item_no = int(m.group(1))
            add({'kind': 'item', 'no': item_no, 'text': m.group(2).strip(),
                 'id': '%s-p%d-i%d' % (article['id'], para_no, item_no)})
            continue

        m = RE_SUBITEM.match(line)
        if m and article is not None:
            add({'kind': 'subitem', 'no': m.group(1), 'text': m.group(2).strip(),
                 'id': '%s-p%d-i%d-%s' % (article['id'], para_no, item_no, m.group(1))})
            continue

        # 남는 것: <1안>, (선택), (예시), ※ 주석, 소제목 등.
        # 사용자 결정에 따라 본문 흐름 그대로 순서를 지켜 넣는다
        if article is None or (article['id'], line) not in DROP_NOTES:
            add({'kind': 'note', 'text': line})

    return doc, notes


# ─── 검증 ────────────────────────────────────────────────────────────────

def verify(doc, notes, src_text):
    squeeze = lambda s: re.sub(r'\s', '', s)
    # 원문 형태로 되돌려서 비교한다. 텍스트만 세면 떼어낸 계층 마커만큼
    # 늘 모자라게 나와서, 진짜 누락과 구분이 안 된다.
    arts, tables, kept = [], 0, [doc['preamble']]
    for c in doc['chapters']:
        kept.append('부칙' if c['appendix'] else '제%d장%s' % (c['no'], c['title']))
        for s in c['sections']:
            if s['no']:
                kept.append('제%d절%s' % (s['no'], s['title']))
            for a in s['articles']:
                arts.append(a)
                kept.append('제%d조【%s】' % (a['no'], a['title']))
                for b in a['blocks']:
                    if b['kind'] == 'table':
                        tables += 1
                        kept += [x['text'] for x in b['cells']]
                    elif b['kind'] == 'para':
                        kept.append((circled(b['no']) or '') + b['text'])
                    elif b['kind'] == 'item':
                        kept.append('%d.%s' % (b['no'], b['text']))
                    elif b['kind'] == 'subitem':
                        kept.append('%s.%s' % (b['no'], b['text']))
                    else:
                        kept.append(b['text'])
    chars = len(squeeze(''.join(kept)))

    n_sec = sum(1 for c in doc['chapters'] for s in c['sections'] if s['no'])
    main = [a['no'] for a in arts if not a['appendix']]
    app = [a['no'] for a in arts if a['appendix']]
    ratio = chars / max(1, len(squeeze(src_text)))

    checks = [
        ('장', len(doc['chapters']) - 1, EXPECT['chapters']),      # 부칙 제외
        ('절', n_sec, EXPECT['sections']),
        ('조 전체', len(arts), EXPECT['articles']),
        ('본조 마지막 번호', main[-1] if main else 0, EXPECT['last_article']),
        ('부칙 조', len(app), EXPECT['appendix']),
        ('본문 표', tables, EXPECT['tables']),
    ]
    ok = True
    print('검증')
    for name, got, want in checks:
        mark = '✓' if got == want else '✗'
        if got != want:
            ok = False
        print('  %s %-16s %4d  (기대 %d)' % (mark, name, got, want))

    gaps = [n for n in range(1, EXPECT['last_article'] + 1) if n not in set(main)]
    dups = sorted({n for n in main if main.count(n) > 1})
    print('  %s %-16s %s' % ('✓' if not gaps and not dups else '✗', '본조 번호 연속성',
                             '1~%d 빠짐·중복 없음' % EXPECT['last_article'] if not gaps and not dups
                             else '빠짐=%s 중복=%s' % (gaps, dups)))
    if gaps or dups:
        ok = False

    print('  %s %-16s %.1f%%  (기대 99%% 이상)' % ('✓' if ratio >= 0.99 else '✗',
                                                 '원문 보존율', ratio * 100))
    if ratio < 0.99:
        ok = False

    # note = 장·절·조·항·호·목 어디에도 안 맞은 줄. 0을 목표로 하는 값이 아니다
    # (<1안>, (선택), (예시), ※ 주석 등은 원래 계층이 없다). 다만 급증하면
    # 파싱이 어긋난 신호이므로 전량을 파일로 남겨 사람이 훑도록 한다.
    inline = [b for a in arts for b in a['blocks'] if b['kind'] == 'note']
    print('  · 계층 없는 줄 %d개 (조문 밖 %d개) → 산출물/미분류_확인용.txt'
          % (len(inline), len(notes)))
    return ok


def collect_notes(doc, orphans):
    out = ['# 계층(장·절·조·항·호·목)에 안 들어간 줄 — 파싱 확인용', '']
    for c in doc['chapters']:
        for s in c['sections']:
            for a in s['articles']:
                for b in a['blocks']:
                    if b['kind'] == 'note':
                        out.append('%-12s %s' % (a['id'], b['text']))
    if orphans:
        out += ['', '# 조문 밖에서 나온 줄 (있으면 파싱이 어긋난 것)'] + orphans
    return '\n'.join(out) + '\n'


# ─── HTML ────────────────────────────────────────────────────────────────

CSS = """
*{box-sizing:border-box}
body{margin:0;font:16px/1.75 -apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;
     color:#1a1a1a;background:#fff}
#wrap{display:flex;height:100vh}
#side{width:320px;flex:none;border-right:1px solid #e0e0e0;display:flex;flex-direction:column;
      background:#fafafa}
#searchbox{padding:12px;border-bottom:1px solid #e0e0e0;background:#fff}
#q{width:100%;padding:9px 11px;font-size:14px;border:1px solid #ccc;border-radius:6px}
#q:focus{outline:2px solid #2b6cb0;outline-offset:-1px;border-color:transparent}
#count{padding:6px 12px;font-size:12px;color:#666;border-bottom:1px solid #eee}
#tree{overflow-y:auto;flex:1;padding:6px 0 40px}
#tree .ch>b,#tree .sec>b{display:block;cursor:pointer;padding:5px 12px;font-weight:600;
     user-select:none}
#tree .ch>b{font-size:14px}
#tree .ch>b:hover,#tree .sec>b:hover{background:#eee}
#tree .sec>b{font-size:13px;font-weight:500;color:#555;padding-left:24px}
#tree a{display:block;padding:3px 12px 3px 36px;font-size:13px;color:#333;
     text-decoration:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#tree a:hover{background:#e8effa}
#tree a.on{background:#2b6cb0;color:#fff}
.collapsed>.kids{display:none}
.collapsed>b::before{content:'▶ '}
.ch>b::before,.sec>b::before{content:'▼ ';font-size:10px;color:#999}
#main{flex:1;overflow-y:auto;padding:32px 44px 120px}
#main h1{font-size:22px;margin:0 0 4px}
#main .date{color:#777;font-size:13px;margin-bottom:28px}
.preamble{background:#f7f7f7;padding:16px 18px;border-radius:8px;margin-bottom:32px;
     font-size:14.5px;color:#444}
.art{margin:0 0 26px;scroll-margin-top:16px}
.art h3{font-size:17px;margin:0 0 4px;padding-top:8px}
.art h3 a{color:#bbb;text-decoration:none;font-size:12px;margin-left:6px}
.art h3 a:hover{color:#2b6cb0}
.crumb{font-size:12px;color:#888;margin-bottom:2px}
.para{margin:5px 0}
.item{margin:3px 0 3px 22px;color:#333}
.subitem{margin:2px 0 2px 46px;color:#444;font-size:15px}
.note{margin:6px 0;color:#7a5c00;background:#fffbe8;padding:4px 10px;border-radius:4px;
     display:inline-block;font-size:14px}
table{border-collapse:collapse;margin:10px 0;font-size:14px}
td{border:1px solid #ccc;padding:5px 9px;vertical-align:top;white-space:pre-line}
tr:first-child td{background:#f2f2f2;font-weight:600}
mark{background:#ffe680;padding:0 1px}
.hidden{display:none}
#empty{color:#888;padding:40px 0}
@media print{
  #side{display:none} #main{overflow:visible;padding:0}
  .hidden{display:block !important}
}
@media (max-width:820px){
  #wrap{flex-direction:column;height:auto} #side{width:100%;height:auto;max-height:44vh}
  #main{padding:20px}
}
"""

JS = """
// 항은 원문자, 호는 맨숫자. 원문자 유니코드는 세 구간으로 흩어져 있다 (1~50)
function circled(n){
  if(n<=20) return String.fromCharCode(0x2460+n-1);
  if(n<=35) return String.fromCharCode(0x3251+n-21);
  if(n<=50) return String.fromCharCode(0x32B1+n-36);
  return n+'.';            // 50항 초과 — 원문자가 없다
}
const D=DATA, byId={};
const tree=document.getElementById('tree'), main=document.getElementById('main'),
      q=document.getElementById('q'), cnt=document.getElementById('count');

function esc(s){const d=document.createElement('div');d.textContent=s;return d.innerHTML}

// 본문 렌더 ─ 조문마다 검색 대상 문자열을 미리 붙여둔다
let bodyHTML='';
for(const c of D.chapters) for(const s of c.sections) for(const a of s.articles){
  const crumb = (c.appendix?'부칙':'제'+c.no+'장 '+c.title) + (s.no?' &gt; 제'+s.no+'절 '+s.title:'');
  let inner='';
  for(const b of a.blocks){
    if(b.kind==='table'){
      const g=[]; for(let r=0;r<b.rows;r++) g.push(new Array(b.cols).fill(null));
      for(const cell of b.cells) if(g[cell.r]) g[cell.r][cell.c]=cell;
      inner+='<table>'+g.map(row=>'<tr>'+row.map(cell=>cell===null?'':
        `<td${cell.rs>1?' rowspan='+cell.rs:''}${cell.cs>1?' colspan='+cell.cs:''}>${esc(cell.text)}</td>`
      ).join('')+'</tr>').join('')+'</table>';
    } else if(b.kind==='para')    inner+=`<p class=para>${esc(circled(b.no)+' '+b.text)}</p>`;
    else if(b.kind==='item')      inner+=`<p class=item>${esc(b.no+'. '+b.text)}</p>`;
    else if(b.kind==='subitem')   inner+=`<p class=subitem>${esc(b.no+'. '+b.text)}</p>`;
    else                          inner+=`<p class=note>${esc(b.text)}</p>`;
  }
  const label = (a.appendix?'부칙 ':'')+'제'+a.no+'조';
  bodyHTML+=`<section class=art id="${a.id}"><div class=crumb>${crumb}</div>`+
    `<h3>${label}【${esc(a.title)}】<a href="#${a.id}">#</a></h3>${inner}</section>`;
}
main.insertAdjacentHTML('beforeend', bodyHTML);

// 트리
let treeHTML='';
for(const c of D.chapters){
  treeHTML+='<div class="ch"><b>'+(c.appendix?'부칙':'제'+c.no+'장 '+esc(c.title))+'</b><div class=kids>';
  for(const s of c.sections){
    const arts=s.articles.map(a=>`<a href="#${a.id}" data-id="${a.id}">${(a.appendix?'부칙 ':'')+'제'+a.no+'조'} ${esc(a.title)}</a>`).join('');
    treeHTML += s.no ? `<div class="sec"><b>제${s.no}절 ${esc(s.title)}</b><div class=kids>${arts}</div></div>` : arts;
  }
  treeHTML+='</div></div>';
}
tree.innerHTML=treeHTML;
document.querySelectorAll('.art').forEach(el=>byId[el.id]=el);

tree.addEventListener('click',e=>{
  if(e.target.tagName==='B'){ e.target.parentElement.classList.toggle('collapsed'); }
});

// 검색 ─ 조문 323개라 순회 필터로 충분하다
const arts=[...document.querySelectorAll('.art')].map(el=>({el, txt:el.textContent}));
const links=[...tree.querySelectorAll('a')];
function search(){
  const k=q.value.trim();
  document.querySelectorAll('mark').forEach(m=>m.replaceWith(m.textContent));
  if(!k){
    arts.forEach(a=>a.el.classList.remove('hidden'));
    links.forEach(a=>a.classList.remove('hidden'));
    cnt.textContent='전체 '+arts.length+'개 조문'; return;
  }
  const re=new RegExp(k.replace(/[.*+?^${}()|[\\]\\\\]/g,'\\\\$&'),'gi');
  let n=0; const hit=new Set();
  for(const a of arts){
    const m=re.test(a.txt); re.lastIndex=0;
    a.el.classList.toggle('hidden',!m);
    if(m){ n++; hit.add(a.el.id);
      a.el.querySelectorAll('p,td,h3').forEach(p=>{
        if(re.test(p.textContent)){ re.lastIndex=0;
          p.innerHTML=p.innerHTML.replace(/(>|^)([^<]+)/g,(w,pre,t)=>pre+t.replace(re,x=>'<mark>'+x+'</mark>'));
        } re.lastIndex=0;
      });
    }
  }
  links.forEach(a=>a.classList.toggle('hidden',!hit.has(a.dataset.id)));
  cnt.textContent=n?n+'개 조문 일치':'일치하는 조문 없음';
}
q.addEventListener('input',search);
search();

// 딥링크 / 현재 위치 표시
function mark(){
  const id=location.hash.slice(1);
  links.forEach(a=>a.classList.toggle('on',a.dataset.id===id));
  if(byId[id]) byId[id].scrollIntoView({block:'start'});
}
addEventListener('hashchange',mark);
if(location.hash) mark();
addEventListener('keydown',e=>{
  if(e.key==='/'&&document.activeElement!==q){e.preventDefault();q.focus();q.select();}
});
"""

PAGE = """<!doctype html>
<html lang=ko><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>%(title)s</title><style>%(css)s</style></head><body>
<div id=wrap>
  <nav id=side>
    <div id=searchbox><input id=q placeholder="조문 검색  (/ 키로 포커스)" autocomplete=off></div>
    <div id=count></div>
    <div id=tree></div>
  </nav>
  <main id=main>
    <h1>%(title)s</h1>
    <div class=date>%(date)s · 전문 및 %(nart)d개 조문</div>
    <div class=preamble>%(preamble)s</div>
  </main>
</div>
<script>const DATA=%(json)s;\n%(js)s</script>
</body></html>
"""


def render(doc):
    n = sum(len(s['articles']) for c in doc['chapters'] for s in c['sections'])
    return PAGE % {'title': html.escape(doc['title']), 'date': doc['date'], 'nart': n,
                   'css': CSS, 'js': JS,
                   'preamble': html.escape(doc['preamble']).replace('\n', '<br>'),
                   'json': json.dumps(doc, ensure_ascii=False, separators=(',', ':'))}


def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    doc, notes = parse(iter_blocks(SRC))

    from hwp2txt import main as extract
    src_text = extract(SRC)

    if not verify(doc, notes, src_text[src_text.index(TEXT_BODY_START):]):
        print('\n검증 실패 — 산출물을 쓰지 않았다.', file=sys.stderr)
        return 1

    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, '모범단협.json'), 'w') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, '모범단협_트리.html'), 'w') as f:
        f.write(render(doc))
    with open(os.path.join(OUT, '미분류_확인용.txt'), 'w') as f:
        f.write(collect_notes(doc, notes))

    print('\n생성: %s/모범단협.json, %s/모범단협_트리.html' % (OUT, OUT))
    return 0


if __name__ == '__main__':
    sys.exit(main())
