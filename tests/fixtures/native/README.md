# Native-format conformance inputs

Small synthetic originals authored independently of the candidate reader. No
network content, real official promises or human golden labels are represented.
`manifest.json` records exact original hashes, MIME types and an authored quote.
Tests never run `generate.py` or rewrite these inputs to match parser output.

DOCX contains split runs and repeated identical paragraphs; spreadsheet inputs
retain localized text/numeric cells and XLSX has a formula without a cached
result. EPUB spine order deliberately differs from manifest/filename order.
HTML includes hidden navigation/script data. All inputs contain non-ASCII text.
Reader/publication/replay tests must establish functionality before any format
is advertised as enabled. `expected_pages=[]` forbids invented PDF geometry.
