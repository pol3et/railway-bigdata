# Legacy binary admission guards — 18 November 2026

User authorised the parser handoff. Keep the installed engine stable during the
requested Linux check; develop bounded rejection helpers separately in
`work/legacy-guard-staging/`. Original controls and prior receipts stay immutable.
Research-orchestrator remains unavailable; read local boundary, owned OLE stream
headers and the primary Microsoft format specifications instead.

Current admission recognises OLE streams and rejects known VBA/encryption stream
names plus Word FIB encryption bits. It does not yet inspect XLS BIFF FilePass,
macro sheet declarations or PPT CurrentUser encryption/VBA record flags. Global
LibreOffice macro disabling and OCI limits remain required even after these
admission checks; a small recogniser is not a complete macro detector.

Primary sources:

- [MS-XLS record numbers](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/43684742-8fcd-4fcd-92df-157d8d7241f9): FilePass 47, BoundSheet8 133.
- [MS-XLS FilePass](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/cf9ae8d5-4e8c-40a2-95f1-3b31f16b5529) and
  [encryption overview](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/0f2ea0a1-9fc8-468d-97aa-9d333b72d106): encryption is indicated before record payloads are encrypted; record headers remain readable.
- [MS-XLS BoundSheet8](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/b9ec509a-235d-424e-871d-f8e721106501): distinguish worksheet/chart from macro/VBA sheet types.
- [MS-XLS BOF](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/4d6a3d1e-d7c5-405f-bbae-d01e9cb79366): BIFF8 has version 0x0600; the macro substream type is distinct from workbook, worksheet and chart.
- [MS-PPT CurrentUserAtom](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/940d5700-e4d7-4fc0-ab48-fed5dbc48bc1) and
  [record types](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/38fb1fa5-0a62-477a-8b14-178df22de812): distinguish the encryption token, CryptoSession and current-user/edit record kinds.
- [MS-PPT VBAInfoAtom](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/93d20ef2-1514-43f9-901c-50c56d3a3073): a nonempty VBA-project flag is independently visible in the record stream.

The retained synthetic XLS has a 1,863-byte Workbook stream with 100 records,
BIFF8 workbook/sheet BOFs and one ordinary BoundSheet8. The retained PPT's Current
User header has the unencrypted token. These were read using the already locked
olefile package, without launching Office/LibreOffice or printing source text.

Plan: first failing tests, then bounded pure stream helpers and owned-marker
negative controls. Cap bytes, records and nesting; refuse malformed lengths and
unsupported older BIFF explicitly. Check original controls still pass. This is
admission evidence, not genuine encrypted-file decryption or exhaustive hostile
document qualification. Install only after the current engine receipt is sealed.

Executed: 16 isolated guard controls pass. Engine admission was then tested first
with four in-memory OLE marker mutations: all four exposed the old missing guard.
After wiring, 68 related tests pass. The markers are owned synthetic controls;
there was no executable macro or genuine encrypted-document success claim.
Installed only after the E286/N56/F31/C64 run was sealed. No rerun of that older
receipt was inferred for the later source changes. Fallback prototype is separate.
