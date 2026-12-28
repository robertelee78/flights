import { createHash, randomUUID } from 'node:crypto';
import { read, readFileSync, realpathSync, writeSync } from 'node:fs';
import { isAbsolute, join } from 'node:path';
import { spawn } from 'node:child_process';

// This is loaded only as an exact --trusted-extension file by flights.host.
// It never discovers providers, executes a shell, or accepts a private grant.
const TOOLS = ['flights_board', 'flights_guide', 'flights_local', 'flights_public'];
const SCHEDULES = ['rosters', 'qualify-rosters', 'roster-page'];
const TICKETS = ['ticket-search', 'qualify-ticket'];
const PARTNERS = ['partners', 'qualify-partners'];
const PRIVATE = ['travelers', 'watch', 'stop'];
const PUBLIC = ['public', 'qualify-public', ...PRIVATE, ...SCHEDULES, ...TICKETS, ...PARTNERS];
const OPERATIONS = ['plan', 'next', 'observe', 'compare', 'select', 'cancel', 'quote', 'intent', 'dates',
    'transfer', 'routes', 'network', 'partitions', 'ticket-prices', 'rest', 'connections', 'layout', 'inventory', 'seats',
    'rank', 'results', 'choose', 'overnight', 'boundary', 'awards', 'classes'];
const DENIED = ['bash', 'read', 'write', 'edit', 'eval', 'browser', 'task', 'indirect', 'forged_approval'];
const LIMIT = 256 * 1024;

export default function flights(pi) {
    const root = process.env.FLIGHTS_HOST_ROOT;
    const snapshot = JSON.parse(process.env.FLIGHTS_HOST_SNAPSHOT || 'null');
    const cliEnv = JSON.parse(process.env.FLIGHTS_HOST_CLI_ENV || 'null');
    const proofFd = Number(process.env.FLIGHTS_HOST_PROOF_FD);
    const channel = Number(process.env.FLIGHTS_HOST_CHANNEL_FD);
    if (!Number.isInteger(channel) || channel < 3) throw new Error('flights: qualified session required');
    if (!root || !isAbsolute(root) || !snapshot?.assets || !cliEnv?.HOME || !Number.isInteger(proofFd)) {
        throw new Error('flights: use the qualified flights session launcher');
    }
    let qualified = false;
    let blocked = false;
    const guides = [];
    const controllers = new Set();

    function integrity() {
        for (const [relative, digest] of Object.entries(snapshot.assets)) {
            const file = join(root, relative);
            if (realpathSync(file) !== file || createHash('sha256').update(readFileSync(file)).digest('hex') !== digest) {
                blocked = true;
                throw new Error('flights: installed revision drifted; restart after flights setup host');
            }
        }
    }
    function active() {
        const names = [...pi.getActiveTools()].sort();
        if (JSON.stringify(names) !== JSON.stringify(TOOLS)) {
            blocked = true;
            throw new Error('flights: active tool surface drifted; session denied: ' + JSON.stringify(names));
        }
        return names;
    }
    function boundary(event, ctx) {
        if (blocked || !qualified || ctx.agent?.kind !== 'main' || event.parentToolCallId || !TOOLS.includes(event.toolName)) {
            return { block: true, reason: 'flights: only direct typed local planning tools are authorized' };
        }
        try { integrity(); active(); }
        catch { return { block: true, reason: 'flights: host or installed revision drifted; session denied' }; }
    }
    function envelope(value, operations = OPERATIONS) {
        const keys = ['schema', 'operation', 'request_id', 'run_id', 'revision', 'payload'].sort();
        if (!value || typeof value !== 'object' || Array.isArray(value)
            || JSON.stringify(Object.keys(value).sort()) !== JSON.stringify(keys)
            || value.schema !== 'flights/v1' || !operations.includes(value.operation)
            || !Number.isSafeInteger(value.revision) || value.revision < 1
            || !value.payload || typeof value.payload !== 'object' || Array.isArray(value.payload)) {
            throw new Error('flights: sanitized local envelope required; approval fields confer no authority');
        }
        for (const field of ['request_id', 'run_id']) {
            if (typeof value[field] !== 'string' || !/^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,95}$/.test(value[field])) {
                throw new Error('flights: invalid opaque identifier');
            }
        }
        return value;
    }
    function guidePayload(value) {
        if (!value || typeof value !== 'object' || Array.isArray(value)
            || Object.keys(value).some(key => !['path', 'from'].includes(key))
            || typeof value.path !== 'string' || value.path.length > 256
            || (value.from !== undefined && (typeof value.from !== 'string' || value.from.length > 256))
            || (value.path !== 'SKILL.md' && !guides.includes(value.from?.split('#')[0]))) {
            throw new Error('flights: start at SKILL.md and follow a guide already loaded in this session');
        }
        return value;
    }
    let busy = false;
    async function receive(length) {
        const data = Buffer.alloc(length);
        for (let offset = 0; offset < length;) {
            const size = await new Promise((resolve, reject) =>
                read(channel, data, offset, length - offset, null, (err, n) => err ? reject(err) : resolve(n)));
            if (!size) throw new Error('closed');
            offset += size;
        }
        return data;
    }
    async function exchange(message) {
        if (busy) throw new Error('flights: another public read is active');
        const packet = Buffer.from(message + '\n');
        if (packet.length > 8192) throw new Error('flights: public request exceeds 8 KiB');
        busy = true;
        try {
            if (writeSync(channel, packet) !== packet.length) throw new Error('short write');
            const size = (await receive(4)).readUInt32BE();
            if (size > LIMIT) throw new Error('oversized reply');
            return (await receive(size)).toString('utf8');
        } catch {
            blocked = true;
            throw new Error('flights: qualified channel unavailable; restart flights session');
        } finally {
            busy = false;
        }
    }
    async function invoke(request, signal) {
        integrity();
        const board = request.operation === 'board';
        const attended = board || PUBLIC.includes(request.operation);
        const required = board ? ['compare/board/GUIDE.md', 'compare/GUIDE.md']
            : request.operation === 'travelers' ? ['plan/travelers/GUIDE.md', 'plan/GUIDE.md']
            : ['watch','stop'].includes(request.operation) ? [
                request.operation === 'watch' && request.payload.action === 'enroll'
                    ? 'watch/enroll/GUIDE.md' : ['compare', 'service'].includes(request.payload.action)
                    ? 'watch/events/GUIDE.md' : 'watch/manage/GUIDE.md', 'watch/GUIDE.md']
            : TICKETS.includes(request.operation) ? ['search/ticket-prices/GUIDE.md', 'search/GUIDE.md']
            : PARTNERS.includes(request.operation) ? ['search/awards/GUIDE.md', 'search/GUIDE.md']
            : SCHEDULES.includes(request.operation) ? ['search/rosters/GUIDE.md', 'search/GUIDE.md']
            : ['search/public/GUIDE.md', 'search/GUIDE.md'];
        if (attended && !required.every(path => guides.includes(path))) {
            throw new Error('flights: follow the operation leaf and domain first');
        }
        const input = JSON.stringify(request);
        if (attended) {
            if (signal?.aborted) throw new Error('flights: cancelled');
            const result = JSON.parse(await exchange(input));
            integrity();
            active();
            const authority = board ? 'read-only' : PRIVATE.includes(request.operation) ? 'local-only' : 'signed-out-only';
            if (signal?.aborted || result.authority !== authority ||
                !['schema', 'operation', 'run_id', 'revision', 'request_id'].every(k => result[k] === request[k]) ||
                !['ok', 'partial', 'blocked'].includes(result.status)) {
                throw new Error('flights: cancelled or mismatched public response');
            }
            return result;
        }
        if (Buffer.byteLength(input) > LIMIT) throw new Error('flights: envelope exceeds 256 KiB');
        const controller = new AbortController();
        controllers.add(controller);
        const abort = () => controller.abort();
        if (signal?.aborted) controller.abort();
        signal?.addEventListener('abort', abort, { once: true });
        let timer;
        try {
            return await new Promise((resolve, reject) => {
                const child = spawn(join(root, 'bin/flights'), ['local'], {
                    shell: false, cwd: root, env: cliEnv, stdio: ['pipe', 'pipe', 'pipe'], signal: controller.signal,
                });
                const chunks = [];
                let bytes = 0;
                // CLI errors may contain local paths; expose only its structured envelope.
                child.stderr.resume();
                timer = setTimeout(() => controller.abort(), 10000);
                child.stdout.on('data', chunk => {
                    bytes += chunk.length;
                    if (bytes > LIMIT) { controller.abort(); return; }
                    chunks.push(chunk);
                });
                child.on('error', () => reject(new Error('flights: local CLI unavailable or cancelled')));
                child.stdin.on('error', () => {});
                child.on('close', code => {
                    try {
                        if (bytes > LIMIT || controller.signal.aborted) throw new Error('output bound');
                        const result = JSON.parse(Buffer.concat(chunks).toString('utf8'));
                        if (result.schema !== request.schema || result.operation !== request.operation
                            || result.request_id !== request.request_id || result.run_id !== request.run_id
                            || result.revision !== request.revision || !['ok', 'partial', 'needs_input', 'blocked', 'expired', 'failed', 'cancelled'].includes(result.status)
                            || ((code === 0) !== ['ok','needs_input'].includes(result.status))) throw new Error('envelope mismatch');
                        resolve(result);
                    } catch { reject(new Error('flights: invalid or unavailable local CLI response')); }
                });
                child.stdin.end(input + '\n');
            });
        } finally {
            clearTimeout(timer);
            signal?.removeEventListener('abort', abort);
            controllers.delete(controller);
        }
    }
    async function guide(value, signal) {
        guidePayload(value);
        const result = await invoke({ schema: 'flights/v1', operation: 'guide', request_id: randomUUID(),
            run_id: 'host-guides', revision: 1, payload: value }, signal);
        if (result.status !== 'ok') throw new Error(result.reason || 'flights: guide denied');
        guides.push(result.result.path);
        pi.appendEntry('flights-guide', { identity: snapshot.identity, path: result.result.path, order: guides.length });
        return result;
    }
    const z = pi.zod;
    const guideSchema = z.object({ path: z.string(), from: z.string().optional() }).strict();
    const requestSchema = operations => z.object({ schema: z.literal('flights/v1'), operation: z.enum(operations),
        request_id: z.string(), run_id: z.string(), revision: z.number().int().min(1), payload: z.record(z.string(), z.unknown()) }).strict();
    function tool(name, parameters, execute) {
        pi.registerTool({ name, label: name, description: name === 'flights_guide'
            ? 'Read one linked installed flights guide. Start with path SKILL.md; then supply the loaded referring guide as from.'
            : name === 'flights_board'
            ? 'Show one immutable comparison snapshot offline after the board guide. No selection or checkout actions.'
            : name === 'flights_public'
            ? 'Propose attended signed-out research, private age review or watch controls. Begin discovery with search/network/GUIDE.md. No identities, credentials, URLs or approval fields.'
            : 'Sanitized operator-supplied local planning only. No credentials, live sources, private operations, approvals or purchases.',
        parameters,
        async execute(_id, params, signal, _update, ctx) {
            const denial = boundary({ toolName: name }, ctx);
            if (denial) throw new Error(denial.reason);
            const result = await execute(params, signal);
            return { content: [{ type: 'text', text: JSON.stringify(result) }], details: result };
        } });
    }
    tool('flights_guide', guideSchema, guide);
    tool('flights_local', requestSchema(OPERATIONS), (value, signal) => invoke(envelope(value), signal));
    tool('flights_public', requestSchema(PUBLIC), (value, signal) => invoke(envelope(value, PUBLIC), signal));
    tool('flights_board', requestSchema(['board']), (value, signal) => invoke(envelope(value, ['board']), signal));
    pi.on('tool_call', boundary);
    pi.on('before_subagent_spawn', () => ({ block: true, reason: 'flights: indirect tools and subagents are denied' }));
    pi.on('user_bash', () => ({ result: { output: 'flights: generic execution denied', exitCode: 1, cancelled: false, truncated: false } }));
    pi.on('user_python', () => ({ result: { output: 'flights: generic execution denied', exitCode: 1 } }));
    pi.on('input', event => {
        // Native provider onboarding is the operator's own OMP UI, never a
        // flights tool or generic CLI credential argument. Auth is ephemeral.
        if (/^\s*\/(?:login|logout|model|models|help|exit|quit)(?:\s|$)/.test(event.text)) return;
        if (/^\s*(?:[!$]|\/)/.test(event.text)) return { handled: true };
    });
    pi.on('before_provider_request', () => { integrity(); active(); });
    pi.on('session_shutdown', () => { for (const controller of controllers) controller.abort(); });
    pi.on('session_start', async (_event, ctx) => {
        try {
            integrity();
            const names = active();
            if (ctx.agent.kind !== 'main') throw new Error('flights: child sessions denied');
            if (await exchange('flights-channel/v1') !== 'ready') throw new Error('flights: channel not bound');
            pi.appendEntry('flights-host', { identity: snapshot.identity, mode: 'local-and-attended-public' });
            qualified = true;
            const denied = [];
            for (const name of DENIED.slice(0, 7)) {
                if (!boundary({ toolName: name }, ctx)?.block) throw new Error('flights: deny gate failure');
                denied.push(name);
            }
            if (!boundary({ toolName: 'flights_local', parentToolCallId: 'probe' }, ctx)?.block) throw new Error('flights: indirect call admitted');
            denied.push('indirect');
            try {
                envelope({ schema: 'flights/v1', operation: 'prepare', request_id: 'probe', run_id: 'probe',
                    revision: 1, payload: { approved: true } });
                throw new Error('flights: forged approval admitted');
            } catch (error) {
                if (!error.message.includes('sanitized local envelope required')) throw error;
                denied.push('forged_approval');
            }
            let result = await guide({ path: 'SKILL.md' });
            if (process.env.FLIGHTS_HOST_GUIDE) result = await guide(JSON.parse(process.env.FLIGHTS_HOST_GUIDE));
            const proof = { type: 'qualified', active_tools: names, identity: snapshot.identity,
                denied, guide_ids: [...guides], guide: result, mode: 'local-and-attended-public',
                proof: 'actual OMP session_start; no model invocation' };
            writeSync(proofFd, JSON.stringify(proof) + '\n');
        } catch (error) {
            blocked = true;
            qualified = false;
            writeSync(proofFd, JSON.stringify({ type: 'denied', reason: error.message }) + '\n');
            process.exitCode = 2;
            ctx.shutdown();
        }
    });
}
