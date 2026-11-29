# Optional private machine MCP socket

The default entrypoint is unchanged: one Actions Runtime listens on authenticated
host loopback. Runtime API-key validation remains mandatory. Neither host networking
nor absence of a user-entered token authenticates a remote machine.

Set `EASY_APPLY_PRIVATE_MCP_UNIX_ENABLED=1` only in a separately reviewed private
deployment. Set `EASY_APPLY_PRIVATE_MCP_PEER_UID` explicitly to the trusted relay's
numeric kernel UID, for example the coordinated UID 12053. There is no default
accepted peer. It must be nonroot and different from the nonroot application UID.
User namespaces must preserve the intended kernel identity; a container label or
forwarded header is not proof of peer identity.

The deployment owner must provision `/run/easy-apply-mcp-peer` as an app-owned
directory with mode 2750 and a dedicated shared group usable by the relay. Mount
only that socket directory into the relay, never the API key, state, profile or
database configuration. The app creates `/run/easy-apply-mcp-peer/mcp.sock` with
mode 0660 and the directory's inherited group. Existing endpoints, symlinks,
unsafe directory modes, missing opt-in, or unsafe UID configuration refuse startup.
Do not automatically delete a stale endpoint: establish that its owner has stopped.

The app entrypoint supervises its single existing Action Server and a local Unix
HTTP frontend. The frontend checks Linux `SO_PEERCRED` before reading a request.
It accepts only `POST /mcp`, exact `Host: mcp.private`, JSON-RPC 2.0 JSON messages,
and the normal initialize/initialized/list/call/ping methods. It rejects caller
Authorization, Cookie, Origin, Forwarded, X-Forwarded-* and session headers. Requests
and responses are bounded to 2 MiB with a 30-second backend timeout. SSE, sessions,
unexpected backend statuses and invalid JSON fail closed. Unknown peers are closed
before upstream access. The Unix endpoint has no TCP listener or external ingress.

The frontend reads the existing local `ACTION_SERVER_API_KEY_FILE`, uses it only
for the fixed authenticated `127.0.0.1:${ACTION_SERVER_PORT:-8080}/mcp` backend, and
never returns it to the relay. No client bearer, OAuth issuer or copied credential
is needed. The original TCP runtime still rejects missing and wrong API keys.
The caller cannot choose an upstream URL, HTTP route, runtime credential or peer UID.

Native JSON responses are forwarded without catalog or tool-result rewriting.
The intended catalog in `qualification/native-tool-names.json` has 36 entries:
29 application actions and the runtime's seven Canvas tools. Generic SQL/file
helpers remain absent. This endpoint is not a read-only filter: all native tools
and existing application confirmation/submission policies remain in force. The
relay owner must apply its independently reviewed caller authorization and approval
policy. Transport identity does not grant user permission for a tool operation.

`scripts/qualify_private_mcp.py` runs only in a disposable application container as
root to establish separate synthetic app/relay/adversary UIDs. It runs one nonroot
runtime, verifies exact native discovery, rejects an unrelated UID even with socket
group access, rejects the app UID and forbidden headers, and checks original TCP
authentication. It issues no `tools/call`, opens no browser, accesses no real
profile and uses no production database. The native CI container has network
disabled, no application-state mounts, and bounded CPU/memory/PIDs. Local boundary
tests use synthetic upstream responses and never contact the live application.

Production activation, relay configuration, socket-directory provisioning, state
backup and rollback belong to the integration/deployment owner. Preserve the
existing persistent volume and DB/TLS/key configuration. Disabling the opt-in
restores the original authenticated runtime startup; do not remove its API key.
No production deployment or actual tool execution is implied by synthetic tests.
