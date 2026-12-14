# KSH operated standard-gauge railway line length

The explicit generic CSV profile selects only `of which: length of railway
operated total` from KSH STADAT table 24.1.1.30. Other road, construction,
double-track and electrified columns remain in the immutable original and are
not imported as this metric. Refresh is manual; this dataset is not registered
in the legacy scheduled grouping configuration.

The retained CSV has annual rows 2001–2025. The first six operated-length cells
are `..` and stay missing. The 19 observed values begin at 7,577 km in 2007 and
end at 7,353 km in 2025. Values remain native kilometres; the physical base
multiplier is 1000 metres per kilometre and display conversion is 1.

KSH's table footnote says that from 2016 MÁV includes lines reserved for
operation when determining operated length. The binding discloses that change;
the CSV has no per-cell break flag, so none is manufactured. This annual stock
has no time roll-up. It is neither individual track length nor kilometres built.

`rail.operated_standard_gauge_route_km` and `ksh.sza0030.operated_route_km`
name this national scope separately from Eurostat `rail.route_km`. The
`national-line` planning recipe shows national first and Eurostat second for an
unqualified single-country request, with separate full ranges and native gaps.
An explicit publisher, saved source or frequency remains binding. Cross-country
comparisons keep the common Eurostat definition; Austria has no KSH binding.

The proposed rows extend seed migration `0055a_line_length_reference.sql`;
`0055b_ksh_line_length_term.sql` adds a non-default generic label alias. The
alias preserves the Eurostat default label while allowing the explicitly scoped
national companion without a fabricated entity correction. The recipe records
"years" as the explicit annual-frequency witness.
Bootstrap verifies the source bytes, imports through `statistics-import/1`,
validates the reviewed catalogue graph, then records audited acceptance.
Fixtures include the original gzip capture, byte receipt, explicit manifest and
an independently selected column oracle. Unit/source-window and PostgreSQL
rollback/retry tests exercise the retained cells.

Sources: [CSV](https://www.ksh.hu/stadat_files/sza/en/sza0030.csv) and
[publisher table and footnote](https://www.ksh.hu/stadat_files/sza/en/sza0030.html).
