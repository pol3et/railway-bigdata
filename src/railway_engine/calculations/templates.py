"""The only engine-specific code: fixed SQL, numeric operands, bound values.

Use exact quotient/remainder rounding to avoid PostgreSQL division's intermediate
scale rounding before the final 12-place rounding. No numeric passes through float.
Each invocation owns a temporary table; the caller's transaction is never committed.
"""

from contextlib import contextmanager
from decimal import Decimal
from uuid import uuid4

from psycopg import sql
from psycopg.errors import QueryCanceled

from .errors import CalculationError

# n/d, rounded once to 12 fractional places, ties away from zero. Multiplication
# by 10^-12 is exact, unlike a second division with an implicit numeric scale.
_ROUNDED = """
 (sign(n)*sign(d) *
  (div(abs(n)*1000000000000,abs(d)) +
   CASE WHEN mod(abs(n)*1000000000000,abs(d))*2 >= abs(d) THEN 1 ELSE 0 END)
  * 0.000000000001::numeric)
"""
_INDEX = (
    """
 WITH pairs AS (
   SELECT r.row_id, r.value * %(scale)s::numeric AS n, b.value AS d,
          ARRAY[r.row_id,b.row_id] AS inputs, r.ordinal
   FROM {table} r JOIN {table} b ON b.group_key=r.group_key
   WHERE b.period=%(base)s AND r.slot=0 AND b.slot=0
 )
 SELECT row_id, CASE WHEN n IS NULL THEN NULL ELSE """
    + _ROUNDED
    + """ END,
        inputs FROM pairs ORDER BY ordinal
"""
)
_CHANGE = """
 WITH pairs AS (
   SELECT r.row_id, (r.value-b.value)*100::numeric AS n, b.value AS d,
          r.value-b.value AS difference, ARRAY[b.row_id,r.row_id] AS inputs,
          r.group_key
   FROM {table} r JOIN {table} b ON b.group_key=r.group_key
   WHERE r.period=%(end)s AND b.period=%(start)s AND r.slot=0 AND b.slot=0
 ) SELECT row_id, {expression}, inputs FROM pairs ORDER BY group_key COLLATE "C"
"""
_APPEND = "SELECT slot,row_id FROM {table} ORDER BY slot,ordinal"


def decimal_output(value):
    """Fail closed if a driver/backend returned a float, nonfinite, or wide value."""
    if type(value) is not Decimal or not value.is_finite():
        raise CalculationError(
            "DECIMAL_COERCION", "The calculation did not return a finite decimal."
        )
    result = format(value, "f")
    if "." in result:
        result = result.rstrip("0").rstrip(".")
    if value.is_zero():
        result = "0"
    if len(result) > 256:
        raise CalculationError(
            "DECIMAL_COERCION", "The exact result exceeds the decimal transport bound."
        )
    return result


class PostgresTemplates:
    def __init__(self, connection):
        self.connection = connection

    @contextmanager
    def _rows(self, rows):
        name = sql.Identifier("calc_" + uuid4().hex)
        try:
            with self.connection.transaction():
                old_timeout = self.connection.execute(
                    "SHOW statement_timeout"
                ).fetchone()[0]
                self.connection.execute(
                    """SELECT set_config('statement_timeout',
                    CASE WHEN current_setting('statement_timeout')='0' THEN '5s'
                    ELSE (least(5000,extract(epoch FROM current_setting('statement_timeout')::interval)*1000)::integer)::text END,true)"""
                )
                self.connection.execute(
                    sql.SQL("""CREATE TEMP TABLE {} (
                    slot integer NOT NULL, ordinal integer NOT NULL, row_id text NOT NULL,
                    group_key text NOT NULL, period text NOT NULL, value numeric
                ) ON COMMIT DROP""").format(name)
                )
                with (
                    self.connection.cursor() as cursor,
                    cursor.copy(sql.SQL("COPY {} FROM STDIN").format(name)) as copy,
                ):
                    for row in rows:
                        copy.write_row(row)
                yield name
                self.connection.execute(sql.SQL("DROP TABLE {}").format(name))
                self.connection.execute(
                    "SELECT set_config('statement_timeout',%s,true)", (old_timeout,)
                )
        except QueryCanceled as exc:
            raise CalculationError(
                "TIMEOUT", "Calculation exceeded the database statement deadline."
            ) from exc

    def append(self, rows):
        with self._rows(rows) as table:
            return self.connection.execute(
                sql.SQL(_APPEND).format(table=table)
            ).fetchall()

    def calculate(self, operation, rows, params):
        with self._rows(rows) as table:
            if operation == "rescale.index_base":
                query = sql.SQL(_INDEX).format(table=table)
                bound = {"scale": params["scale"], "base": params["base"]}
            elif operation in ("change.diff", "change.pct"):
                expression = "difference" if operation == "change.diff" else _ROUNDED
                query = sql.SQL(_CHANGE).format(
                    table=table, expression=sql.SQL(expression)
                )
                bound = {"start": params["start"], "end": params["end"]}
            else:
                raise CalculationError(
                    "UNSUPPORTED_FEATURE",
                    "Calculation is outside the enabled registry.",
                )
            result = self.connection.execute(query, bound).fetchall()
        return [
            (rid, None if value is None else decimal_output(value), inputs)
            for rid, value, inputs in result
        ]

    def fractions(self, counts):
        rows = [
            (0, i, str(i), "coverage", str(i), str(n))
            for i, (n, d) in enumerate(counts)
        ]
        rows += [
            (1, i, str(i), "coverage", str(i), str(d))
            for i, (n, d) in enumerate(counts)
        ]
        query = (
            """WITH pairs AS (
            SELECT r.value AS n,b.value AS d,r.ordinal
            FROM {table} r JOIN {table} b ON r.ordinal=b.ordinal
            WHERE r.slot=0 AND b.slot=1
        ) SELECT CASE WHEN d=0 THEN NULL ELSE """
            + _ROUNDED
            + """ END FROM pairs ORDER BY ordinal"""
        )
        with self._rows(rows) as table:
            result = self.connection.execute(
                sql.SQL(query).format(table=table)
            ).fetchall()
        return [None if value is None else decimal_output(value) for (value,) in result]

    def arithmetic(self, operation, jobs, params, *, scales, frequency):
        """One bounded temporary relation for a batch of output dependency sets."""
        rows=[(0,i,str(j)+':'+str(i),str(j),str(i),value)
              for j,values in enumerate(jobs) for i,value in enumerate(values)]
        aggregate = operation in ('window','roll_up','aggregate')
        fn = params.get('fn') if aggregate else operation
        expressions = {'sum':'total','mean':_ROUNDED,'median':_ROUNDED,
                       'min':'minimum','max':'maximum','count':'amount::numeric',
                       'geo_difference':'first_value-last_value','ratio':_ROUNDED,'share':_ROUNDED,
                       'unit_scale':'first_value*%(unit_factor)s::numeric',
                       'cagr':"round(100::numeric*(power(last_value/first_value::numeric(1000,500), %(exponent)s::numeric)-1),12)"}
        if fn not in expressions: raise CalculationError('INVALID_ARGUMENT','Unknown arithmetic formula.')
        n = 'total' if fn=='mean' else 'middle_sum' if fn=='median' else 'first_value*%(left_scale)s::numeric'
        if fn=='share': n += '*100::numeric'
        d = 'amount::numeric' if fn=='mean' else 'middle_count::numeric' if fn=='median' else 'last_value*%(right_scale)s::numeric'
        query="""WITH ranked AS (
          SELECT *,row_number() OVER(PARTITION BY group_key ORDER BY value,ordinal) AS position,
                 count(*) OVER(PARTITION BY group_key) AS size FROM {table}
        ), grouped AS (
          SELECT group_key, sum(value) AS total, min(value) AS minimum, max(value) AS maximum,
                 count(*) AS amount, (array_agg(value ORDER BY ordinal))[1] AS first_value,
                 (array_agg(value ORDER BY ordinal DESC))[1] AS last_value,
                 sum(value) FILTER(WHERE position IN ((size+1)/2,(size+2)/2)) AS middle_sum,
                 count(*) FILTER(WHERE position IN ((size+1)/2,(size+2)/2)) AS middle_count
          FROM ranked GROUP BY group_key
        ), pairs AS (SELECT *, {numerator} AS n, {denominator} AS d FROM grouped)
        SELECT group_key,{expression} FROM pairs"""
        exponent='1'
        if operation=='cagr':
            from .core import _period_number
            from decimal import localcontext
            with localcontext() as context:
                context.prec=700
                factor=1 if params['basis']=='period' else {'A':1,'Q':4,'M':12}[frequency]
                exponent=format(Decimal(factor)/Decimal(_period_number(params['to'],frequency)-_period_number(params['from'],frequency)),'f')
        bound=dict(left_scale=scales[0],right_scale=scales[-1],exponent=exponent)
        if operation=='unit_scale':
            from .unit_scales import factor
            bound['unit_factor']=factor(scales[0],params['unit'])
        with self._rows(rows) as table:
            output=self.connection.execute(sql.SQL(query).format(table=table,numerator=sql.SQL(n),
                denominator=sql.SQL(d),expression=sql.SQL(expressions[fn])),bound).fetchall()
        result=[None]*len(jobs)
        for key,value in output: result[int(key)]=decimal_output(value)
        return result
