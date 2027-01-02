import json, sys
def esc(s): return s.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')
def emit(title, lines):
    chunk, n = [], 0
    for line in lines + [None]:
        if chunk and (line is None or len("\n".join(chunk + [line]).encode()) > 3400):
            print(f"::notice title={title}-{n}::" + esc("\n".join(chunk))); chunk, n = [], n + 1
        if line is not None:
            chunk.append(line)
clean = lambda s: s.replace('\t', ' ').replace('\n', ' ')
rep, title = json.load(open(sys.argv[1], encoding='utf-8')), sys.argv[2]
if title.startswith('adj'):
    from tlwu_eval import adjacent
    emit(title, ["\t".join([r['id'], *(f"{r['variants'][v]['secs']:.2f}\t{int(bool(r['variants'][v]['leak']))}\t{r['variants'][v]['chrf']}\t{clean(r['variants'][v]['out'])}" for v in adjacent.VARIANTS)]) for r in rep['cases']])
else:
    emit(title, ["\t".join([r['id'], *(f"{int(r[k]['invented'])}\t{clean(r['out'][k])}" for k in ('baseline', 'context'))]) for r in rep['cases'] if r['pair'].startswith('ru')])
