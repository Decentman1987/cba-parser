"""판정 결과 → 엑셀 비교표 + HTML 대조 뷰.

    python3 build_report.py A지부_2024

판정은 지부 조문 기준으로 하지만 보고서는 모범단협 조문 기준으로 뒤집는다.
"모범단협의 이 조항이 우리 지부에 있는가"가 교섭에서 쓰는 질문이기 때문이다.
어느 지부 조문에도 대응하지 않은 모범 조항은 '미대응'으로 남는다.
"""
import html
import json
import os
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

LEVEL_COLOR = {'미달': 'FFF2CC', '충족': 'E2EFDA', '상회': 'DDEBF7',
               '판단보류': 'F2F2F2', '미대응': 'FCE4EC'}
LEVEL_ORDER = ['미대응', '미달', '판단보류', '충족', '상회']

HEADERS = ['장', '절', '조', '모범단협 조문', '모범단협 본문',
           '지부 조', '지부 조문', '지부 본문', '수준', '판정 근거', '검토필요']
WIDTHS = [16, 18, 7, 24, 60, 7, 22, 60, 9, 52, 8]


def load(name):
    verd = json.load(open('판정_%s.json' % name))['판정']
    std = json.load(open('산출물/모범단협.json'))
    branch = json.load(open('산출물/%s.json' % name))
    return verd, std, branch


def body_of(a):
    out = []
    for b in a['blocks']:
        if b['kind'] == 'table':
            out.append('[표]')
        elif b['kind'] == 'para':
            out.append('%d. %s' % (b['no'], b['text']))
        elif b['kind'] == 'item':
            out.append('  %d) %s' % (b['no'], b['text']))
        elif b['kind'] == 'subitem':
            out.append('    %s. %s' % (b['no'], b['text']))
        else:
            out.append(b['text'])
    return '\n'.join(out)


def build_rows(verd, std, branch):
    """모범단협 조문 기준으로 뒤집는다."""
    barts = {a['id']: a for c in branch['chapters'] for s in c['sections']
             for a in s['articles']}
    # 모범 조문 id → 이 조문에 대응한다고 판정된 지부 조문들
    rev = {}
    for bid, v in verd.items():
        for sid in v['matched_std_ids']:
            rev.setdefault(sid, []).append((bid, v))

    rows = []
    for c in std['chapters']:
        cname = '부칙' if c['appendix'] else '제%d장 %s' % (c['no'], c['title'])
        for s in c['sections']:
            sname = '제%d절 %s' % (s['no'], s['title']) if s['no'] else ''
            for a in s['articles']:
                hits = rev.get(a['id'], [])
                if not hits:
                    rows.append([cname, sname, a['no'], a['title'], body_of(a),
                                 '', '', '', '미대응',
                                 '%s 단협에서 이 조항에 대응하는 조문을 찾지 못했다.'
                                 % branch.get('branch', ''), ''])
                    continue
                for bid, v in sorted(hits, key=lambda x: barts[x[0]]['no']):
                    ba = barts[bid]
                    rows.append([cname, sname, a['no'], a['title'], body_of(a),
                                 ba['no'], ba['title'], body_of(ba),
                                 v['level'], v['reason'],
                                 '○' if v['level'] == '판단보류' else ''])
    return rows, barts, verd


def write_xlsx(rows, barts, verd, branch, path):
    wb = Workbook()
    ws = wb.active
    ws.title = '조문대조'

    note = ('※ 이 표의 수준 판정(미달·충족·상회)은 조문을 읽고 내린 판단이며 최종 확인은 사람이 해야 합니다. '
            '판단보류 항목과 근거란을 함께 확인하세요.')
    ws.append([note])
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(HEADERS))
    ws.cell(1, 1).font = Font(bold=True, color='C00000')
    ws.cell(1, 1).alignment = Alignment(vertical='center')

    ws.append(HEADERS)
    for i, w in enumerate(WIDTHS, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for cell in ws[2]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill('solid', fgColor='D9D9D9')
        cell.alignment = Alignment(horizontal='center', vertical='center')

    for r in rows:
        ws.append(r)
        row = ws[ws.max_row]
        color = LEVEL_COLOR.get(r[8])
        if color:
            row[8].fill = PatternFill('solid', fgColor=color)
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical='top')

    ws.freeze_panes = 'A3'
    ws.auto_filter.ref = 'A2:%s%d' % (get_column_letter(len(HEADERS)), ws.max_row)

    # 지부 고유 조항
    ws2 = wb.create_sheet('지부고유조항')
    ws2.append(['지부 조', '조문', '본문', '설명'])
    for i, w in enumerate([8, 26, 70, 60], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    for cell in ws2[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill('solid', fgColor='D9D9D9')
    for bid, v in sorted(verd.items(), key=lambda x: barts[x[0]]['no']):
        if v['verdict'] == 'branch_only':
            ba = barts[bid]
            ws2.append([ba.get('label', '제%d조' % ba['no']), ba['title'], body_of(ba), v['reason']])
    for row in ws2.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical='top')

    # 요약
    ws3 = wb.create_sheet('요약')
    counts = {k: 0 for k in LEVEL_ORDER}
    for r in rows:
        counts[r[8]] = counts.get(r[8], 0) + 1
    ws3.append(['구분', '건수', '설명'])
    desc = {'미대응': '모범단협에 있으나 지부 단협에 없는 조항',
            '미달': '대응 조문이 있으나 모범단협 기준에 못 미침',
            '판단보류': '지향이 다르거나 추가 자료가 있어야 판단 가능',
            '충족': '모범단협 기준을 실질적으로 충족',
            '상회': '모범단협 기준을 넘어섬'}
    for k in LEVEL_ORDER:
        ws3.append([k, counts.get(k, 0), desc[k]])
    ws3.append([])
    ws3.append(['지부 조문 수', len(barts), ''])
    ws3.append(['지부 고유 조항',
                sum(1 for v in verd.values() if v['verdict'] == 'branch_only'), ''])
    for i, w in enumerate([14, 10, 52], 1):
        ws3.column_dimensions[get_column_letter(i)].width = w
    for cell in ws3[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill('solid', fgColor='D9D9D9')

    wb.save(path)
    return counts


PAGE = """<!doctype html>
<html lang=ko><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>%(title)s</title><style>
*{box-sizing:border-box}
body{margin:0;font:15px/1.7 -apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;color:#1a1a1a;background:#fff}
header{padding:16px 24px;border-bottom:1px solid #ddd;position:sticky;top:0;background:#fff;z-index:5}
h1{font-size:19px;margin:0 0 8px}
.warn{background:#fff4f4;border-left:3px solid #c00;padding:7px 11px;font-size:13px;color:#900;margin-bottom:10px}
.bar{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.bar input{padding:7px 10px;font-size:14px;border:1px solid #ccc;border-radius:6px;min-width:210px}
.bar button{padding:6px 11px;font-size:13px;border:1px solid #ccc;background:#fff;border-radius:14px;cursor:pointer}
.bar button.on{background:#2b6cb0;color:#fff;border-color:#2b6cb0}
.cnt{font-size:13px;color:#666;margin-left:auto}
main{padding:14px 24px 80px}
.row{display:grid;grid-template-columns:1fr 1fr;gap:14px;border:1px solid #e2e2e2;border-radius:8px;
     margin-bottom:12px;overflow:hidden}
.col{padding:12px 14px}
.col.std{background:#fbfbfb;border-right:1px solid #eee}
.crumb{font-size:11.5px;color:#888}
h3{font-size:15px;margin:2px 0 6px}
.txt{font-size:13.5px;white-space:pre-line;color:#333;max-height:15em;overflow-y:auto}
.tag{display:inline-block;padding:1px 9px;border-radius:11px;font-size:12px;font-weight:600;margin-bottom:5px}
.reason{font-size:13px;color:#444;background:#fafafa;border-top:1px solid #eee;padding:9px 14px;grid-column:1/-1}
.none .col.branch{color:#b00;font-size:13.5px}
@media (max-width:800px){.row{grid-template-columns:1fr}.col.std{border-right:none;border-bottom:1px solid #eee}}
</style></head><body>
<header>
  <h1>%(title)s</h1>
  <div class=warn>수준 판정은 조문을 읽고 내린 판단입니다. 최종 확인은 사람이 해야 하며, 특히 '판단보류' 항목은 근거란을 확인하세요.</div>
  <div class=bar>
    <input id=q placeholder="조문 검색" autocomplete=off>
    <button data-f=all class=on>전체</button>
    <button data-f=미대응>미대응</button><button data-f=미달>미달</button>
    <button data-f=판단보류>판단보류</button><button data-f=충족>충족</button>
    <button data-f=상회>상회</button>
    <span class=cnt id=cnt></span>
  </div>
</header>
<main id=main></main>
<script>
const ROWS=%(json)s;
const COLOR={'미대응':'#fce4ec','미달':'#fff2cc','충족':'#e2efda','상회':'#ddebf7','판단보류':'#f2f2f2'};
const esc=s=>{const d=document.createElement('div');d.textContent=s||'';return d.innerHTML};
const main=document.getElementById('main'), q=document.getElementById('q'), cnt=document.getElementById('cnt');
main.innerHTML=ROWS.map((r,i)=>`<section class="row ${r[8]==='미대응'?'none':''}" data-lv="${r[8]}" data-i="${i}">
  <div class="col std"><div class=crumb>${esc(r[0])} ${esc(r[1])}</div>
    <h3>제${r[2]}조 ${esc(r[3])}</h3><div class=txt>${esc(r[4])}</div></div>
  <div class="col branch"><span class=tag style="background:${COLOR[r[8]]}">${r[8]}</span>
    ${r[5]?`<h3>지부 제${r[5]}조 ${esc(r[6])}</h3><div class=txt>${esc(r[7])}</div>`
          :'<div>대응 조문 없음</div>'}</div>
  <div class=reason>${esc(r[9])}</div></section>`).join('');
const secs=[...document.querySelectorAll('.row')];
let filter='all';
function apply(){
  const k=q.value.trim();
  let n=0;
  for(const s of secs){
    const okF = filter==='all'||s.dataset.lv===filter;
    const okQ = !k||s.textContent.includes(k);
    const show = okF&&okQ;
    s.style.display=show?'':'none';
    if(show)n++;
  }
  cnt.textContent=n+' / '+secs.length+'건';
}
q.addEventListener('input',apply);
document.querySelectorAll('.bar button').forEach(b=>b.addEventListener('click',()=>{
  document.querySelectorAll('.bar button').forEach(x=>x.classList.remove('on'));
  b.classList.add('on'); filter=b.dataset.f; apply();
}));
apply();
</script></body></html>
"""


def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    name = sys.argv[1] if len(sys.argv) > 1 else 'A지부_2024'
    verd, std, branch = load(name)
    rows, barts, verd = build_rows(verd, std, branch)

    xlsx = '산출물/%s_비교.xlsx' % name
    counts = write_xlsx(rows, barts, verd, branch, xlsx)

    htm = '산출물/%s_대조.html' % name
    title = '%s %s 단협 · 모범단협 대비 분석' % (branch.get('branch', name), branch.get('year', ''))
    open(htm, 'w').write(PAGE % {
        'title': html.escape(title),
        'json': json.dumps(rows, ensure_ascii=False, separators=(',', ':'))})

    print('%s %s' % (branch.get('branch'), branch.get('year')))
    print('  모범단협 조문 %d개 기준, 대조행 %d개' % (
        sum(len(s['articles']) for c in std['chapters'] for s in c['sections']), len(rows)))
    for k in LEVEL_ORDER:
        print('    %-6s %4d' % (k, counts.get(k, 0)))
    print('\n생성: %s\n      %s' % (xlsx, htm))
    return 0


if __name__ == '__main__':
    sys.exit(main())
