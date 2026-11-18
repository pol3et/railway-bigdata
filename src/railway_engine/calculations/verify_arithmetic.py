"""Independent rational replay of arithmetic for result admission, without SQL."""
from decimal import Decimal, localcontext
from fractions import Fraction
from .core import _period_number
from .templates import decimal_output


def rounded(value):
    value=Fraction(value)
    q,r=divmod(abs(value.numerator)*10**12,value.denominator)
    units=(q+(2*r>=value.denominator))*(-1 if value<0 else 1)
    with localcontext() as ctx:
        ctx.prec=600
        return decimal_output(Decimal(units)*Decimal('0.000000000001'))


def exact(value):
    # All exact operations combine finite decimal inputs, so a finite expansion
    # exists; enough precision covers the bounded transport plus a 10k row sum.
    with localcontext() as ctx:
        ctx.prec=1000
        return decimal_output(Decimal(value.numerator)/Decimal(value.denominator))


class VerificationEngine:
    def append(self, rows):
        return [(r[0],r[2]) for r in sorted(rows,key=lambda r:(r[0],r[1]))]

    def calculate(self,operation,rows,p):
        groups={}
        for row in rows: groups.setdefault(row[3],{})[row[4]]=row
        result=[]
        for _,group in sorted(groups.items()):
            if operation=='rescale.index_base':
                base=group[p['base']]
                for row in sorted(group.values(),key=lambda r:r[1]):
                    value=None if row[5] is None else rounded(Fraction(row[5])*Fraction(p['scale'])/Fraction(base[5]))
                    result.append((row[2],value,[row[2],base[2]]))
            else:
                left,right=group[p['start']],group[p['end']]
                difference=Fraction(right[5])-Fraction(left[5])
                value=exact(difference) if operation=='change.diff' else rounded(100*difference/Fraction(left[5]))
                result.append((right[2],value,[left[2],right[2]]))
        return result

    def arithmetic(self,op,jobs,p,*,scales,frequency):
        results=[]
        for job in jobs:
            if not job: results.append(None); continue
            values=[Fraction(v) for v in job]
            if op=='geo_difference': value=exact(values[0]-values[1])
            elif op=='unit_scale':
                from .unit_scales import UNITS
                value=exact(values[0]*Fraction(scales[0])/Fraction(UNITS[p['unit']]['scale']))
            elif op in ('ratio','share'):
                value=rounded(values[0]*Fraction(scales[0])/values[1]/Fraction(scales[-1])*(100 if op=='share' else 1))
            elif op=='cagr':
                with localcontext() as ctx:
                    ctx.prec=700
                    factor=1 if p['basis']=='period' else {'A':1,'Q':4,'M':12}[frequency]
                    exponent=Decimal(factor)/Decimal(_period_number(p['to'],frequency)-_period_number(p['from'],frequency))
                    value=rounded((ctx.power(Decimal(job[1])/Decimal(job[0]),exponent)-1)*100)
            else:
                fn=p['fn']; ordered=sorted(values); n=len(ordered)
                if fn=='sum': value=exact(sum(values))
                elif fn=='mean': value=rounded(sum(values)/n)
                elif fn=='median': value=rounded((ordered[(n-1)//2]+ordered[n//2])/2)
                elif fn=='count': value=str(n)
                elif fn=='min': value=exact(ordered[0])
                elif fn=='max': value=exact(ordered[-1])
                else: raise ValueError('Unknown arithmetic verifier')
            results.append(value)
        return results
