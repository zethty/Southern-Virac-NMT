import csv, re, unicodedata, random, statistics, collections, pathlib, sys
import openpyxl
from difflib import SequenceMatcher
P=pathlib.Path(__file__).resolve().parent
src=pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else P.parent/'Corpus_final.xlsx'
def clean(s):
 s=unicodedata.normalize('NFC',str(s or '')); s=re.sub(r'<[^>]+>|[\u200b-\u200d\ufeff]','',s); return ' '.join(s.translate(str.maketrans('‘’“”',"''\"\"")).split())
def norm(s): return ' '.join(re.sub(r'[^\w\s]','',s.casefold()).split())
def tokens(s): return re.findall(r"[^\W\d_]+",unicodedata.normalize("NFC",s).casefold())
raw=list(openpyxl.load_workbook(src,read_only=True).get_sheet_by_name('Cleaned Corpus').values)[1:]; rows=[]; seen=set(); invalid=duplicates=0
for a,b,*_ in raw:
 r=(clean(a),clean(b)); k=tuple(map(norm,r))
 if not all(k): invalid+=1; continue
 if k in seen: duplicates+=1; continue
 seen.add(k); rows.append(r)
N=len(rows); parent=list(range(N))
def root(i):
 while parent[i]!=i: parent[i]=parent[parent[i]]; i=parent[i]
 return i
def union(i,j): parent[root(i)]=root(j)
for c in (0,1):
 d={}
 for i,r in enumerate(rows):
  k=norm(r[c]); union(i,d[k]) if k in d else None; d[k]=i
# Group near-identical strings (character similarity >= .90, minimum 15 characters).
for c in (0,1):
 vals=[norm(r[c]) for r in rows]
 for i,a in enumerate(vals):
  if len(a)<15: continue
  for j in range(i):
   b=vals[j]
   if len(b)<15 or min(len(a),len(b))/max(len(a),len(b))<.82: continue
   if SequenceMatcher(None,a,b,autojunk=False).ratio()>=.90: union(i,j)
groups=collections.defaultdict(list)
for i in range(N): groups[root(i)].append(i)
rng=random.Random(42); g=list(groups.values()); rng.shuffle(g); g.sort(key=len,reverse=True)
counts=[int(N*.7),int(N*.15)]; counts.append(N-sum(counts)); splits=[[],[],[]]
for group in g:
 options=[i for i in range(3) if counts[i]-len(splits[i])>=len(group)]
 if not options: raise ValueError('Cannot fit groups into target counts')
 i=max(options,key=lambda i:counts[i]-len(splits[i])); splits[i].extend(group)
def write(name, data):
 with (P/name).open('w',encoding='utf-8',newline='') as f: w=csv.writer(f); w.writerow(['SOUTHERN','ENGLISH']); w.writerows(data)
write('corpus_cleaned.csv',rows)
for name,ids in zip(['train','validation','test'],splits): rng.shuffle(ids); write(name+'.csv',[rows[i] for i in ids])
for c in (0,1):
 sets=[{norm(rows[i][c]) for i in ids} for ids in splits]; assert not any(sets[i]&sets[j] for i in range(3) for j in range(i))
assert sorted(sum(splits,[]))==list(range(N))
lines=['# Corpus vocabulary and preprocessing report','',f'Input rows: {len(raw)}; retained: {N}; invalid: {invalid}; normalized duplicate pairs removed: {duplicates}.',f'Split sizes: {list(map(len,splits))}; grouped components: {len(g)}; largest group: {max(map(len,g))}.','Exact normalized source and target overlap across splits: zero. Near-identical strings grouped at character similarity >= 0.90 (minimum length 15); semantic leakage not ruled out.','', '| Language | Tokens | Types | TTR | Mean length | Median | Min | Max |','|---|---:|---:|---:|---:|---:|---:|---:|']
for c,name in enumerate(['Southern','English']):
 ts=[tokens(r[c]) for r in rows]; lengths=list(map(len,ts)); freq=collections.Counter(sum(ts,[])); total=sum(lengths); lines.append(f'| {name} | {total} | {len(freq)} | {len(freq)/total:.4f} | {statistics.mean(lengths):.2f} | {statistics.median(lengths)} | {min(lengths)} | {max(lengths)} |')
 with (P/f'{name.lower()}_length_distribution.csv').open('w',newline='') as f: w=csv.writer(f); w.writerow(['word_count','sentence_count']); w.writerows(sorted(collections.Counter(lengths).items()))
 with (P/f'{name.lower()}_word_frequency.csv').open('w',newline='',encoding='utf-8') as f: w=csv.writer(f); w.writerow(['word','frequency']); w.writerows(freq.most_common())
lines+=['','Tokenization: NFC, casefolding, Unicode letter sequences excluding digits and underscores.','For reference overlap see the separate Colab notebook and combined Vocabulary_Analysis.md.','Linguistic accuracy, spelling consistency and source provenance require human confirmation.']
(P/'Baseline_Analysis_Recomputed.md').write_text('\n'.join(lines),encoding='utf-8'); print('\n'.join(lines))
