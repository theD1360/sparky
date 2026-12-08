/** Form model of the MCP server dialog and its translation to and from the API payload. */

export const emptyMcpForm = () => ({
  name: '',
  transportMode: 'stdio',
  command: 'python',
  argsText: '',
  url: '',
  type: 'sse',
  transport: '',
  bearerToken: '',
  description: '',
  // eslint-disable-next-line no-template-curly-in-string
  envText: 'PYTHONPATH=${PYTHONPATH:-/app/agent/src}',
  disabled: false,
});

export const serverToForm = (server) => {
  const isRemote = Boolean(server.url);
  const envText = server.env
    ? Object.entries(server.env)
        .map(([k, v]) => `${k}=${v}`)
        .join('\n')
    : '';
  return {
    name: server.name || '',
    transportMode: isRemote ? 'remote' : 'stdio',
    command: server.command || 'python',
    argsText: Array.isArray(server.args) ? server.args.join('\n') : '',
    url: server.url || '',
    type: server.type || 'sse',
    transport: server.transport || '',
    bearerToken: server.bearerToken || '',
    description: server.description || '',
    envText,
    disabled: Boolean(server.disabled),
  };
};

export const parseEnvText = (text) => {
  const env = {};
  String(text || '')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .forEach((line) => {
      const idx = line.indexOf('=');
      if (idx > 0) {
        env[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
      }
    });
  return Object.keys(env).length ? env : undefined;
};

export const formToPayload = (form, { includeName = false } = {}) => {
  const payload = {
    description: form.description || undefined,
    disabled: Boolean(form.disabled),
    env: parseEnvText(form.envText),
  };
  if (includeName) {
    payload.name = form.name.trim();
  }
  if (form.transportMode === 'stdio') {
    payload.command = form.command.trim();
    payload.args = String(form.argsText || '')
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean);
  } else {
    payload.url = form.url.trim();
    if (form.transport) payload.transport = form.transport.trim();
    if (form.type) payload.type = form.type.trim();
    // A masked token ("***...") is sent back as is; the backend keeps the stored one.
    if (form.bearerToken) payload.bearerToken = form.bearerToken;
  }
  return payload;
};
