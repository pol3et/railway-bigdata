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
        if 'series_id' in row and 'period_key' in row and 'value_num' in row:
            grouped.setdefault((e['group_id'],row['series_id']),[]).append((row,e))
    proposals=[]
    for (group,series),rows in sorted(grouped.items()):
        rows.sort(key=lambda x:x[0]['period_key'])
        numeric_rows=[pair for pair in rows if pair[0]['value_num'] is not None]
        for operation in ('lookup','difference','percent_change','index'):
            selected=numeric_rows[:1] if operation=='lookup' else numeric_rows[:2]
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
    widget_proposals=[]
    for (group,series),rows in sorted(grouped.items()):
        cells=[dict(series=series,period=r['period_key'],value=r['value_num'],status=r.get('value_status','observed'),flags=r.get('cell_flags',[])) for r,e in rows]
        model=WidgetOracle(cells)
        sequence=[dict(operation='create',result=dict(ok=True,version=1,state=model.state))]
        for op,params in [('rescale',{'base_period':cells[0]['period']}),('annotate',{}),('undo',{})]:
            sequence.append(dict(operation=op,result=model.apply(op,base_version=model.version,**params)))
        widget_proposals.append(dict(id=digest([group,series,sequence,'widget-fraction/1']),origin='generated',
            oracle_revision='widget-fraction/1',group_id=group,series_id=series,record_ids=[e['record_id'] for r,e in rows],
            corpus_sha256=digest(corpus),case_version_required='new',sequence=sequence,human_confirmed=False))
    return dict(schema_version='railway-oracle-proposals-v2',seed=seed,oracle_revision=REVISION,
        proposals=proposals,widget_proposals=widget_proposals,review_sample=sample,
        widget_review_sample=[rng.choice(widget_proposals)['id']] if widget_proposals else [],sample_status='pending')


class WidgetOracle:
    """Independent proposal model; values are exact fractions, never production outputs."""
    def __init__(self,cells):
        from copy import deepcopy
        if not cells:raise ValueError('empty series')
        self._validate(cells)
        self.history=[dict(cells=deepcopy(cells),base_period=None,estimate_keys=[])]
        self.version=1

    @staticmethod
    def _validate(cells):
        keys=[(c['series'],c['period']) for c in cells]
        if len(keys)!=len(set(keys)):raise ValueError('duplicate series period')
        for c in cells:
            if c['value'] is not None:
                if not isinstance(c['value'],str):raise ValueError('exact decimal strings required')
                Fraction(c['value'])

    @property
    def state(self):
        from copy import deepcopy
        return deepcopy(self.history[-1])

    def apply(self,operation,*,base_version,**params):
        from copy import deepcopy
        if base_version!=self.version:return dict(ok=False,code='STALE_VERSION')
        state=self.state
        if operation=='undo':
            if self.version<2:return dict(ok=False,code='NO_UNDO')
            state=deepcopy(self.history[-2])
        elif operation=='annotate':
            state['estimate_keys']=[[c['series'],c['period']] for c in state['cells'] if c['status'] in ('estimated_publisher','estimated_chart_read')]
        elif operation in ('append','rescale'):
            cells=deepcopy(params['cells']) if operation=='append' else state['cells']
            self._validate(cells)
            if operation=='append' and {(c['series'],c['period']) for c in cells}&{(c['series'],c['period']) for c in state['cells']}:
                return dict(ok=False,code='DUPLICATE_KEYS')
            base=params.get('base_period') if operation=='rescale' else state['base_period']
            if base is not None:
                bases={c['series']:c for c in cells if c['period']==base}
                for series in {c['series'] for c in cells}:
                    c=bases.get(series)
                    if c is None or c['value'] is None or c['status'] in ('suppressed','not_observed','not_applicable','incomplete_period'):
                        return dict(ok=False,code='BASE_MISSING')
                    if Fraction(c['value'])==0:return dict(ok=False,code='BASE_ZERO')
                denominators={series:Fraction(c['value']) for series,c in bases.items()}
                for c in cells:
                    if c['value'] is not None:c['value']=decimal(Fraction(c['value'])/denominators[c['series']]*100)
            state['cells']=state['cells']+cells if operation=='append' else cells
            state['base_period']=base
        else:return dict(ok=False,code='UNSUPPORTED_OPERATION')
        self.history.append(state);self.version+=1
        return dict(ok=True,version=self.version,state=self.state,origin='generated',human_confirmed=False,oracle_revision='widget-fraction/1')
