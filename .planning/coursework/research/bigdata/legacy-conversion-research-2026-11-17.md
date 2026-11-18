# Legacy conversion research — qualification pending

No LibreOffice executable or qualified conversion image exists in this workspace.
Do not run legacy files on the host or enable the path before isolation tests.
Source admission should verify bounded OLE structure and WordDocument / Workbook /
PowerPoint Document streams against MIME; encrypted inputs must refuse. The locked
environment already contains olefile 0.47 transitively, but a direct dependency
must be declared/relocked if production code imports it.

Run conversion in a separate externally provisioned image pinned by digest, with
OS network=none, root/input read-only, a fresh bounded temporary profile/output,
no credentials or daemon socket, dropped capabilities, no-new-privileges and
actual memory/CPU/time/PID/output caps. Terminate/reap only the named conversion
on timeout. Never put Docker privileges in the normal parse worker.

The official LibreOffice schema exposes DisableMacrosExecution, which disables
script execution regardless of MacroSecurityLevel. Very-high level alone still
permits trusted-location macros. Use an enforced fresh profile, disable macros
globally and clear trusted locations; qualify that with a real hostile fixture.
Native conversion is first; PDF fallback needs a retained native-failure reason.
Retain original hash, converted hash, converter version/image/policy and both input
dependencies. Converted text must not be labelled verified original text unless
original replay is proven. This conversion/publication decision still needs a
reviewed concrete implementation and real DOC/XLS/PPT fixtures.

Primary references inspected:
- https://raw.githubusercontent.com/LibreOffice/core/libreoffice-7.4.7.2/officecfg/registry/schema/org/openoffice/Office/Common.xcs
- https://help.libreoffice.org/latest/en-US/text/shared/optionen/macrosecurity_sl.html
- https://help.libreoffice.org/latest/en-US/text/shared/guide/start_parameters.html
- https://docs.docker.com/reference/cli/docker/container/run/

No conversion, build, security qualification or legacy fixture success is claimed.
