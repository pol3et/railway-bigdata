"""Independent rational oracle; deliberately imports no production calculations."""
from fractions import Fraction

REVISION = "fraction-oracle/1"

def decimal(value, places=12):
    scaled=value*10**places
    sign=-1 if scaled<0 else 1
    n,d=abs(scaled.numerator),scaled.denominator
    whole,remainder=divmod(n,d)
    if remainder*2>=d: whole+=1
    digits=str(whole).zfill(places+1)
    text=(digits[:-places]+'.'+digits[-places:]).rstrip('0').rstrip('.')
    return ('-' if sign<0 and whole else '')+text

def calculate(operation, values):
    if not values or any(not isinstance(v,str) for v in values):
        raise ValueError("oracle needs exact decimal strings")
    numbers=[Fraction(v) for v in values]
    if operation=='lookup' and len(numbers)==1:
        return values[0]
    if len(numbers)!=2:
        raise ValueError("binary oracle needs two values")
    left,right=numbers
    if operation=='difference':
        # Exact finite decimal difference; keep all source digits.
        places=max(len(v.partition('.')[2]) for v in values)
        return decimal(right-left,max(1,places))
    if operation not in ('percent_change','index'):
        raise ValueError("unsupported independent operation")
    if left==0:
        raise ValueError("zero base")
    return decimal((right-left)/left*100 if operation=='percent_change' else right/left*100)

def generate(corpus, *, seed=1):
    """Return oracle proposals plus a deterministic human-review sample, never confirmed gold."""
    import json,random
    from railway_engine.review import digest
    grouped={}
    for e in corpus['entries']:
        row=json.loads(e['content'])
        if row.get('value_num') is not None:
            grouped.setdefault((e['group_id'],row['series_id']),[]).append((row,e))
    proposals=[]
    for (group,series),rows in sorted(grouped.items()):
        rows.sort(key=lambda x:x[0]['period_key'])
        for operation in ('lookup','difference','percent_change','index'):
            selected=rows[:1] if operation=='lookup' else rows[:2]
            if len(selected)!=(1 if operation=='lookup' else 2):continue
            values=[r['value_num'] for r,e in selected]
            try:value=calculate(operation,values)
            except ValueError:continue
            proposals.append(dict(id=digest([group,series,operation,values]),origin='generated',oracle_revision=REVISION,
                operation=operation,group_id=group,series_id=series,record_ids=[e['record_id'] for r,e in selected],
                corpus_sha256=digest(corpus),input_values=values,value=value,human_confirmed=False))
    rng=random.Random(seed); sample=[]
    for operation in ('lookup','difference','percent_change','index'):
        candidates=[p['id'] for p in proposals if p['operation']==operation]
        if candidates:sample.append(rng.choice(candidates))
    return dict(schema_version='railway-oracle-proposals-v1',seed=seed,oracle_revision=REVISION,
        proposals=proposals,review_sample=sample,sample_status='pending')
