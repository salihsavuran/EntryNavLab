"""Generate a GitHub-renderable research overview or filter it locally."""
import argparse
from collections import Counter
import html
import json
from pathlib import Path
from tools.knowledge_base import load_data, validate_all, scan_privacy


def render(query='', evidence=''):
    errors = validate_all()
    if errors:
        raise ValueError(errors)
    data = load_data(Path('knowledge'))
    review = json.loads(Path('reports/research-validation.json').read_text())
    by_id = {r['id']: r for r in review['findings']}
    if set(by_id) != {f['id'] for f in data['findings']}:
        raise ValueError('review coverage')
    out = ['# EntryNavLab · Forschungsübersicht', '',
           '25.12.2026 · HU_ENTRYNAV · **Original-HMI offen** · Synthetischer ARM-Gast getestet', '',
           '[Hardware](#hardware) · [Firmware](#firmware) · [Befunde](#befunde) · [Konflikte](#konflikte) · [Abhängigkeiten](#abhängigkeiten) · [Fragen](#fragen) · [Quellen](#quellen)', '',
           'Die Ziel-SWFL passt zu fünf Paketen von UPD07032. Für das HMI fehlen versionsgleiche Manifeste. Die Variante 130.026.001 dient nur zum Vergleich.', '']

    def cell(v):
        if isinstance(v, list):
            v = ', '.join(map(str,v))
        return html.escape(str(v)).replace('|','&#124;').replace('\n',' ').replace('[','&#91;')

    def table(title, cols, rows):
        out.extend(['## '+title, '', '| '+' | '.join(cols)+' |', '|'+ '---|'*len(cols)])
        for row in rows:
            if query.casefold() in str(row).casefold():
                out.append('| '+' | '.join(map(cell,row))+' |')
        out.append('')

    table('Hardware',['Variante','HWEL','BTLD','SWFL','Quelle'],
          ([v['label'],v['identifiers']['hwel'],v['identifiers']['btld'],v['identifiers']['swfl'],v['sources']] for v in data['variants']))
    table('Firmware',['Update','Paket','Version','Funktion'],
          ([p['update'],p['package_id'],p['version'],p['role']] for p in data['firmware']['target_packages']))
    out.extend(['## Befunde',''])
    selected = [f for f in data['findings'] if (not evidence or f['evidence']==evidence)
                and query.casefold() in str((f,by_id[f['id']])).casefold()]
    counts = Counter(by_id[f['id']]['status'] for f in selected)
    out.extend([' · '.join(f'**{n}** {k}' for k,n in sorted(counts.items())) or 'Keine Treffer',''])
    for k in sorted({f['evidence'] for f in selected}):
        out.extend([f'### {k}', ''])
        for f in selected:
            if k == f['evidence']:
                r = by_id[f['id']]
                out.append(f"- **{f['id']} · {cell(f['title'])}** ({r['status']}) — {cell(r['review'])} [{cell(f['sources'])}](#quellen)")
        out.append('')
    table('Konflikte',['ID','Frage','Status','Beide Positionen'],
          ([c['conflict_id'],c['topic'],c['status'],[p['claim'] for p in c['positions']]] for c in data['conflicts']))
    table('Abhängigkeiten',['Benötigt von','Komponente','Anbieterstatus'],
          ([d['needed_by'],d['component'],d['provider_status']] for d in data['dependencies']['dependencies']))
    table('Fragen',['Prio','ID','Frage','Nächster Beleg'],
          ([q['priority'],q['question_id'],q['question'],q['needed_evidence']] for q in sorted(data['questions'],key=lambda x:x['priority'])))
    out.extend(['## Quellen',''])
    for s in data['sources']:
        url = s['url'] or ''
        title = cell(s['title'])
        link = f'[{title}]({url})' if url.startswith('https://') and not any(c in url for c in '() \n') else title
        out.append(f"- {s['id']} · {link}")
    result = '\n'.join(out)+'\n'
    if scan_privacy([('overview',result)]):
        raise ValueError('privacy check failed')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--search',default='')
    parser.add_argument('--evidence',default='')
    args = parser.parse_args()
    print(render(args.search,args.evidence),end='')
